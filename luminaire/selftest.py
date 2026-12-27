# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 chainonyourdoor <https://github.com/chainonyourdoor>

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from luminaire.build.branding import _ensure_scmversion_support, _set_defconfig_localversion
from luminaire.build.compile import build_kleaf_args, prune_disabled_rust_modules
from luminaire.build.defconfig import apply_defconfig_kleaf, apply_fragment_to_defconfig, extract_default_lsm
from luminaire.build.verify import _find_kleaf_config, _find_kleaf_release, verify_build
from luminaire.context import BuildContext, parse_build_system
from luminaire.kernel.core import patch_mkcompile_h, patch_module_bypass, patch_openssl3_compat
from luminaire.ksu.checkpoint.engine import derive_checkpoint_components
from luminaire.ksu.checkpoint.proposals import _component_label
from luminaire.ksu.checkpoint.manifest import _resolve_component
from luminaire.ksu.mirrors import mirror_repo, mirror_source_url, mirror_susfs_prefix
from luminaire.ksu.runner import finalize_version_display
from luminaire.ksu.quirks import align_fuse_dirent_hook, align_input_hook
from luminaire.ksu.deinline import deinline_patch
from luminaire.patch import kconfig_add_source, resolve_versioned_patch, scan_patch_rejects
from luminaire.proc import COLOR_RED, COLOR_RESET, LuminaireError, fail, github_summary, group, log, make_executable, ok, parse_clang_version
from luminaire.registry import Features, load_feature_module
from luminaire.contract import validate
from luminaire.release.telegram.compose import assert_all_variants_staged, build_post_payload, build_shared_env, load_metas
from luminaire.release.telegram.format import _code_block

REPO_ROOT = Path(__file__).resolve().parent.parent


class _IsolatedEnvCase(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_env = os.environ.copy()

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self._saved_env)


class FeaturesAndContextTests(_IsolatedEnvCase):
    def test_features_load_and_resolvers(self) -> None:
        features = Features.load(REPO_ROOT)
        self.assertEqual(features.resolve_android_version("6.1"), "android14")
        self.assertEqual(features.resolve_android_version("6.12"), "android16")
        self.assertEqual(features.resolve_kernel_branch("6.1", "lts"), "android14-6.1-lts")
        self.assertEqual(features.resolve_kernel_branch("6.1", "base"), "android14-6.1")
        self.assertEqual(features.kabi_patches("5.10"), ["sysvipc_below_6_12", "posix_mqueue_5_10"])
        self.assertEqual(features.kabi_patches("6.12"), ["sysvipc_6_12"])
        self.assertTrue(features.supports_version("patches", "bore", "6.12"))
        self.assertTrue(features.supports_version("patches", "bore", "6.6"))
        self.assertFalse(features.supports_version("patches", "bore", "5.10"))

        gki = Features.load(REPO_ROOT, device="GKI")
        self.assertEqual(gki.device_name, "")
        self.assertEqual(gki.resolve_kernel_version("Auto"), "6.1")

        duchamp = Features.load(REPO_ROOT, device="duchamp")
        self.assertEqual(duchamp.device_name, "duchamp")
        self.assertEqual(duchamp.resolve_kernel_version("Auto"), "6.1")

        onyx = Features.load(REPO_ROOT, device="onyx")
        self.assertEqual(onyx.device_name, "onyx")
        self.assertEqual(onyx.resolve_kernel_version("Auto"), "6.6")
        self.assertIn("icc_crc", onyx.device_patches())
        self.assertTrue(onyx.device_patches()["banner"].get("kleaf_only"))
        self.assertIn("CONFIG_MCA_BYPASS", onyx.device_patches()["bypasscharging"].get("configs", []))

    def test_parse_build_system(self) -> None:
        self.assertEqual(parse_build_system("Kleaf - AOSP"), ("KLEAF", "aosp"))
        self.assertEqual(parse_build_system("Make - Neutron"), ("MAKE", "neutron"))
        self.assertEqual(parse_build_system("Make - ZyC"), ("MAKE", "zyc"))

    def test_kleaf_args_disable_kmi_trim(self) -> None:
        os.environ["KERNEL_VERSION"] = "6.6"
        os.environ["KERNEL_VARIANT"] = "VANILLA"
        os.environ["BUILD_SYSTEM"] = "Kleaf - AOSP"
        os.environ["LTO_MODE"] = "THIN"
        ctx = BuildContext.from_env(REPO_ROOT)
        ctx.branding_kleaf_args = ["--noincompatible_strict_action_env"]
        args = build_kleaf_args(ctx)
        self.assertIn("--notrim", args)
        self.assertIn("--lto=thin", args)
        self.assertNotIn("--action_env=MALLOC_ARENA_MAX=2", args)

        os.environ["LTO_MODE"] = "FULL"
        ctx_full = BuildContext.from_env(REPO_ROOT)
        ctx_full.branding_kleaf_args = ["--noincompatible_strict_action_env"]
        args_full = build_kleaf_args(ctx_full)
        self.assertIn("--notrim", args_full)
        self.assertIn("--lto=full", args_full)
        self.assertIn("--action_env=MALLOC_ARENA_MAX=2", args_full)

    def test_state_roundtrip_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            os.environ["KERNEL_VERSION"] = "6.1"
            os.environ["KERNEL_VARIANT"] = "KSU"
            os.environ["BUILD_SYSTEM"] = "Make - Neutron"
            os.environ["LTO_MODE"] = "THIN"
            os.environ["CCACHE_DIR"] = str(tmp / ".ccache")
            os.environ["CCACHE_MAXSIZE"] = "900M"
            summary_file = tmp / "summary.md"
            os.environ["GITHUB_STEP_SUMMARY"] = str(summary_file)
            ctx = BuildContext.from_env(REPO_ROOT)
            orig_ws = BuildContext.workspace_dir
            BuildContext.workspace_dir = property(lambda self: tmp / "ws")  # type: ignore[assignment]
            try:
                ctx.sublevel = "196"
                ctx.build_user = "chainonyourdoor"
                ctx.build_host = "LuminaireCI"
                ctx.localversion = "-android14-11-Luminaire"
                ctx.build_timestamp = "Thu Dec 24 00:00:00 UTC 2026"
                ctx.compiler_string = "Neutron Clang 20.0.0"
                ctx.branding_kleaf_args = ["--noincompatible_strict_action_env"]
                ctx.ksu_dir = tmp / "KernelSU"
                ctx.lsm_append = ["baseband_guard"]
                ctx.applied_patches = ["bore", "bbrv3"]
                ctx.applied_addons = ["droidspaces"]
                ctx.addon_versions = {"droidspaces": "v1.0"}
                ctx.expected_configs = {"CONFIG_KSU=y", "CONFIG_BBG=y"}
                ctx.build_seconds = 125
                ctx.zip_path = tmp / "Ak3.zip"
                ctx.zip_name = "Ak3.zip"
                ctx.save_state()

                os.environ.pop("KBUILD_BUILD_USER", None)
                os.environ.pop("COMPILER_STRING", None)
                restored = BuildContext.load_state(REPO_ROOT)
                self.assertEqual(restored.sublevel, "196")
                self.assertEqual(restored.compiler_string, "Neutron Clang 20.0.0")
                self.assertEqual(restored.lsm_append, ["baseband_guard"])
                self.assertEqual(restored.applied_patches, ["bore", "bbrv3"])
                self.assertEqual(restored.addon_versions, {"droidspaces": "v1.0"})
                self.assertEqual(restored.expected_configs, {"CONFIG_KSU=y", "CONFIG_BBG=y"})
                self.assertEqual(restored.build_seconds, 125)
                self.assertEqual(restored.zip_name, "Ak3.zip")
                self.assertEqual(os.environ.get("KBUILD_BUILD_USER"), "chainonyourdoor")
                self.assertEqual(os.environ.get("COMPILER_STRING"), "Neutron Clang 20.0.0")
            finally:
                BuildContext.workspace_dir = orig_ws  # type: ignore[assignment]

            with group("outer"):
                with group("inner"):
                    github_summary("### Test Summary")
            self.assertIn("### Test Summary", summary_file.read_text(encoding="utf-8"))


class DefconfigAndCorePatchTests(_IsolatedEnvCase):
    def test_kleaf_fragment_no_double_config_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            defconfig = tmp / "gki_defconfig"
            fragment = tmp / "luminaire.fragment"
            defconfig.write_text("CONFIG_UBSAN=y\nCONFIG_RCU_TRACE=y\nCONFIG_SWAP=n\n", encoding="utf-8")
            fragment.write_text("# CONFIG_UBSAN is not set\nCONFIG_RCU_TRACE=n\nCONFIG_SWAP=y\n", encoding="utf-8")

            apply_fragment_to_defconfig(defconfig, fragment)
            lines = defconfig.read_text(encoding="utf-8").splitlines()
            self.assertIn("# CONFIG_UBSAN is not set", lines)
            self.assertIn("# CONFIG_RCU_TRACE is not set", lines)
            self.assertIn("CONFIG_SWAP=y", lines)
            self.assertFalse(any("CONFIG_CONFIG_" in l for l in lines))

    def test_extract_default_lsm_scoped_to_config_lsm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            kconfig = Path(tmp_str) / "Kconfig"
            kconfig.write_text(
                'config LSM\n'
                '\tstring "Ordered list of enabled LSMs"\n'
                '\tdefault "lockdown,yama,selinux" if DEFAULT_SECURITY_SELINUX\n'
                '\tdefault "landlock,lockdown,yama,selinux,bpf"\n'
                '\n'
                'config UNRELATED_AFTER_LSM\n'
                '\tstring "Other"\n'
                '\tdefault "wrong_value"\n',
                encoding="utf-8",
            )
            self.assertEqual(extract_default_lsm(kconfig), "landlock,lockdown,yama,selinux,bpf")

    def test_openssl3_compat_handles_61_612_and_510(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            f61 = tmp / "extract-61.c"
            f61.write_text("#ifdef USE_PKCS11_ENGINE\nstatic const char *key_pass;\n#endif\n", encoding="utf-8")
            self.assertTrue(patch_openssl3_compat(f61))
            self.assertIn("#define USE_PKCS11_ENGINE", f61.read_text(encoding="utf-8"))
            self.assertFalse(patch_openssl3_compat(f61))

            f612 = tmp / "extract-612.c"
            f612.write_text("#  define USE_PKCS11_ENGINE\n#ifdef USE_PKCS11_ENGINE\nstatic const char *key_pass;\n#endif\n", encoding="utf-8")
            self.assertFalse(patch_openssl3_compat(f612))

            f510 = tmp / "extract-510.c"
            f510.write_text("static const char *key_pass;\n", encoding="utf-8")
            self.assertFalse(patch_openssl3_compat(f510))

    def test_module_bypass_and_mkcompile_h_and_branding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            ver_c = tmp / "module.c"
            ver_c.write_text("bad_version:\n\treturn 0;\n", encoding="utf-8")
            patch_module_bypass(ver_c)
            self.assertIn("return 1;", ver_c.read_text(encoding="utf-8"))

            mk = tmp / "mkcompile_h"
            mk.write_text('CC_VERSION="$4"\nLD_VERSION=$(echo foo\n)\n', encoding="utf-8")
            self.assertTrue(patch_mkcompile_h(mk, "Neutron Clang 20.0.0"))
            self.assertIn('CC_VERSION="Neutron Clang 20.0.0"', mk.read_text(encoding="utf-8"))

            setlocal = tmp / "setlocalversion"
            setlocal.write_text('scm_version() {\n\tcd "$srctree"\n\techo foo\n}\n', encoding="utf-8")
            _ensure_scmversion_support(setlocal)
            self.assertIn(".scmversion", setlocal.read_text(encoding="utf-8"))

            defcfg = tmp / "gki_defconfig"
            defcfg.write_text('CONFIG_LOCALVERSION="-4k"\n', encoding="utf-8")
            _set_defconfig_localversion(defcfg, "")
            self.assertEqual(defcfg.read_text(encoding="utf-8").strip(), 'CONFIG_LOCALVERSION=""')

    def test_kleaf_full_lto_disables_zstd_debug_info(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            os.environ["KERNEL_VERSION"] = "6.6"
            os.environ["KERNEL_VARIANT"] = "VANILLA"
            os.environ["BUILD_SYSTEM"] = "Kleaf - AOSP"
            os.environ["LTO_MODE"] = "FULL"
            ctx = BuildContext.from_env(REPO_ROOT)
            defcfg = tmp / "gki_defconfig"
            defcfg.write_text("CONFIG_DEBUG_INFO_COMPRESSED_ZSTD=y\n", encoding="utf-8")
            orig_prop = BuildContext.defconfig_path
            BuildContext.defconfig_path = property(lambda self: defcfg)  # type: ignore[assignment]
            try:
                apply_defconfig_kleaf(ctx)
            finally:
                BuildContext.defconfig_path = orig_prop  # type: ignore[assignment]
            lines = defcfg.read_text(encoding="utf-8").splitlines()
            self.assertIn("# CONFIG_DEBUG_INFO_COMPRESSED_ZSTD is not set", lines)
            self.assertIn("CONFIG_DEBUG_INFO_COMPRESSED_NONE=y", lines)

    def test_kleaf_rust_module_pruning_and_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            defcfg = tmp / "gki_defconfig"
            mod_bzl = tmp / "modules.bzl"
            init_kc = tmp / "Kconfig"
            init_kc.write_text(
                "config RUST\n\tdepends on !DEBUG_INFO_BTF || (PAHOLE_HAS_LANG_EXCLUDE && !LTO)\n",
                encoding="utf-8",
            )
            sample_bzl = (
                "_ARM64_GKI_MODULES_LIST = [\n"
                '    "arch/arm64/crypto/aes-neon-blk.ko",\n'
                '    "drivers/android/binder/rust_binder.ko",\n'
                "]\n"
                "_KUNIT_RUST_MODULES_LIST = [\n"
                '    "drivers/android/tests/wrapfd_kunit.ko",\n'
                "]\n"
            )
            defcfg.write_text("CONFIG_RUST=y\nCONFIG_DEBUG_INFO_BTF=y\n", encoding="utf-8")
            mod_bzl.write_text(sample_bzl, encoding="utf-8")
            self.assertFalse(prune_disabled_rust_modules(defcfg, mod_bzl, init_kc, "NONE"))
            self.assertIn("rust_binder.ko", mod_bzl.read_text(encoding="utf-8"))

            self.assertTrue(prune_disabled_rust_modules(defcfg, mod_bzl, init_kc, "THIN"))
            pruned = mod_bzl.read_text(encoding="utf-8")
            self.assertNotIn("rust_binder.ko", pruned)
            self.assertNotIn("wrapfd_kunit.ko", pruned)
            self.assertIn("aes-neon-blk.ko", pruned)
            self.assertIn("_KUNIT_RUST_MODULES_LIST = []", pruned)

            mod_bzl.write_text(sample_bzl, encoding="utf-8")
            defcfg.write_text("CONFIG_DEBUG_INFO_BTF=y\n", encoding="utf-8")
            self.assertTrue(prune_disabled_rust_modules(defcfg, mod_bzl, init_kc, "NONE"))
            self.assertNotIn("rust_binder.ko", mod_bzl.read_text(encoding="utf-8"))

            kc = tmp / "Kconfig"
            kc.write_text('menu "Outer"\nmenu "Inner"\nendmenu\nendmenu\n', encoding="utf-8")
            kconfig_add_source(kc, "drivers/test/Kconfig", "Test")
            kc_lines = kc.read_text(encoding="utf-8").splitlines()
            self.assertEqual(kc_lines, ['menu "Outer"', 'menu "Inner"', "endmenu", 'source "drivers/test/Kconfig"', "endmenu"])

            script = tmp / "tool.sh"
            script.write_text("#!/bin/sh\n", encoding="utf-8")
            make_executable(script)
            self.assertTrue(os.access(script, os.X_OK))
            self.assertEqual(parse_clang_version("Neutron clang version 20.1.3 (foo)"), "20.1.3")
            self.assertEqual(parse_clang_version("unknown compiler"), "")

    def test_mglru_supports_store_enabled_and_enabled_store(self) -> None:
        features = Features.load(REPO_ROOT)
        mglru_mod = load_feature_module(features.feature_dir("addons", "mglru"))
        assert mglru_mod is not None
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            os.environ["KERNEL_VERSION"] = "6.6"
            os.environ["KERNEL_VARIANT"] = "VANILLA"
            ctx = BuildContext.from_env(REPO_ROOT)
            orig_ksrc = BuildContext.kernel_src
            BuildContext.kernel_src = property(lambda self: tmp)  # type: ignore[assignment]
            try:
                (tmp / "mm").mkdir()
                vmscan = tmp / "mm" / "vmscan.c"
                for fn_name in ("store_enabled", "enabled_store"):
                    vmscan.write_text(
                        f"static ssize_t {fn_name}(struct kobject *kobj, struct kobj_attribute *attr,\n"
                        "\t\t\t     const char *buf, size_t len)\n"
                        "{\n"
                        "\telse if (kstrtouint(buf, 0, &caps))\n"
                        "\t\treturn -EINVAL;\n"
                        "\n"
                        "\tfor (i = 0; i < NR_LRU_GEN_CAPS; i++) {\n"
                        "\t\tif (i == LRU_GEN_CORE)\n"
                        "\t\t\tlru_gen_change_state(enabled);\n"
                        "\t}\n"
                        "}\n",
                        encoding="utf-8",
                    )
                    self.assertTrue(mglru_mod.apply(ctx, features.feature_dir("addons", "mglru")))
                    patched = vmscan.read_text(encoding="utf-8")
                    self.assertIn("lru_gen_change_state(true);", patched)
                    self.assertIn("luminaire: force MGLRU on", patched)
            finally:
                BuildContext.kernel_src = orig_ksrc  # type: ignore[assignment]


class PatchAndKsuTests(_IsolatedEnvCase):
    def test_resolve_versioned_patch_fallback(self) -> None:
        base = REPO_ROOT / "features" / "patches" / "bore" / "patches"
        p612 = resolve_versioned_patch(base, "6.12", "bore-v*.patch")
        self.assertEqual(p612.name, "bore-v7.0.2.patch")
        p66 = resolve_versioned_patch(base, "6.6", "bore-v*.patch")
        self.assertEqual(p66.name, "bore-v7.0.1.patch")
        p61 = resolve_versioned_patch(base, "6.1", "bore-v*.patch")
        self.assertEqual(p61.name, "bore-v7.0.1.patch")
        self.assertTrue((REPO_ROOT / "kernel" / "kabi" / "sysvipc_below_6_12.patch").is_file())
        self.assertTrue((REPO_ROOT / "features" / "patches" / "ds4" / "patches" / "6.1" / "ds4-clones.patch").is_file())
        self.assertTrue((REPO_ROOT / "features" / "patches" / "ds4" / "patches" / "6.6" / "ds4-clones.patch").is_file())

        with tempfile.TemporaryDirectory() as tmp_str:
            common_dir = Path(tmp_str) / "common"
            common_dir.mkdir()
            generic = common_dir / "generic.patch"
            generic.write_text("diff\n", encoding="utf-8")
            self.assertEqual(resolve_versioned_patch(Path(tmp_str), "6.6", "*.patch"), generic)

    def test_registry_autodiscovery_and_feature_scripts(self) -> None:
        features = Features.load(REPO_ROOT)
        self.assertEqual(len(features.tokens("patches")), 11)
        self.assertEqual(len(features.tokens("addons")), 5)
        self.assertEqual(len(features.tokens("ksu")), 7)
        self.assertIn("bore", features.probes())
        links = features.telegram_links()
        self.assertIn("MIDORISU", links["variants"])
        self.assertIn("NoMount", links["mountless"])
        self.assertIn("droidspaces", links["addons"])

        for kind in ("patches", "addons", "ksu"):
            for token in features.tokens(kind):
                fdir = features.feature_dir(kind, token)
                self.assertTrue((fdir / "meta.json").is_file(), f"Missing meta.json for {kind}/{token}")
                self.assertTrue((fdir / "README.md").is_file(), f"Missing README.md for {kind}/{token}")
                mod = load_feature_module(fdir)
                if mod is not None:
                    self.assertTrue(callable(getattr(mod, "apply", None)), f"{kind}/{token}/apply.py missing apply()")

        for dev in ("duchamp", "onyx"):
            ddir = REPO_ROOT / "devices" / dev
            self.assertTrue((ddir / "device.json").is_file())
            self.assertTrue((ddir / "README.md").is_file())

        mglru_mod = load_feature_module(features.feature_dir("addons", "mglru"))
        self.assertIsNotNone(mglru_mod)
        assert mglru_mod is not None
        self.assertTrue(callable(getattr(mglru_mod, "patch_mglru_vmscan", None)))

    def test_metadata_and_workflow_contract(self) -> None:
        self.assertEqual(validate(REPO_ROOT), [])

    def test_contract_reports_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            root = Path(tmp_str) / "repo"
            for name in (".github", "kernel", "features", "devices"):
                shutil.copytree(REPO_ROOT / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(root / "features" / "addons" / "ntsync", root / "features" / "addons" / "newaddon")
            meta = root / "features" / "patches" / "bore" / "meta.json"
            meta.write_text(meta.read_text(encoding="utf-8").replace('"probe"', '"prboe"'), encoding="utf-8")
            errors = "\n".join(validate(root))
            self.assertIn("toggles is missing 'newaddon'", errors)
            self.assertIn("unknown key 'prboe'", errors)

    def test_scan_patch_rejects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            src = Path(tmp_str)
            (src / "ok.c").write_text("", encoding="utf-8")
            scan_patch_rejects(src)
            (src / "bad.c.rej").write_text("reject", encoding="utf-8")
            with self.assertRaises(LuminaireError):
                scan_patch_rejects(src)

    def test_checkpoint_components_and_resolution(self) -> None:
        features = Features.load(REPO_ROOT)
        self.assertEqual(
            features.variant_order(),
            ["KSU", "KOWSU", "KSUNEXT", "SUKISU", "BAKASU", "FINASU", "MIDORISU", "VANILLA"],
        )
        self.assertEqual(features.variant_display_name("SUKISU"), "SukiSU-Nova")
        self.assertEqual(features.variant_display_name("VANILLA"), "Vanilla")

        catalog = features.mirror_catalog()
        self.assertEqual(len(catalog), 16)
        self.assertEqual(mirror_repo("ksu", features), "dikafarabian/KernelSU")
        self.assertEqual(mirror_repo("midorisu_kow", features), "dikafarabian/MidoriSU")
        self.assertEqual(mirror_repo("susfs_ksunext", features), "dikafarabian/susfs4ksu")
        self.assertEqual(mirror_source_url("susfs_ksunext", features, "6.1"), "https://gitlab.com/pershoot/susfs4ksu.git")
        self.assertEqual(mirror_susfs_prefix("susfs_ksunext", features, "6.1"), "pershoot/")
        self.assertEqual(mirror_susfs_prefix("susfs_ksunext", features, "6.6"), "")

        self.assertEqual(derive_checkpoint_components("KSU", True, features), ["ksu", "susfs_ksu"])
        self.assertEqual(derive_checkpoint_components("SUKISU", True, features), ["sukisu_builtin", "susfs_sukisu"])
        self.assertEqual(derive_checkpoint_components("SUKISU", False, features), ["sukisu"])
        self.assertEqual(derive_checkpoint_components("MIDORISU", True, features), ["midorisu", "susfs_midorisu", "midorisu_kow"])
        self.assertEqual(_component_label("sukisu_builtin", features), "SukiSU-Nova (builtin)")
        self.assertEqual(_component_label("midorisu_kow", features), "MidoriSU (extras)")
        self.assertEqual(_component_label("susfs_finasu", features), "SuSFS (FinaSU)")

        manifest = {"ksu": {"pin": "aaaa1111", "skip": ["bbbb2222"]}}
        self.assertEqual(_resolve_component(manifest, "ksu", "KSU", "cccc3333", "Release"), ("aaaa1111", False))
        self.assertEqual(_resolve_component(manifest, "ksu", "KSU", "bbbb2222", "Build"), ("aaaa1111", False))
        self.assertEqual(_resolve_component(manifest, "ksu", "KSU", "cccc3333", "Build"), ("cccc3333", True))

    def test_finalize_version_display_with_and_without_uapi(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            gh_env = tmp / "gh_env"
            gh_env.write_text("", encoding="utf-8")
            klog = tmp / "kbuild.log"
            klog.write_text("-- KernelSU version: 32776\n", encoding="utf-8")

            os.environ["GITHUB_ENV"] = str(gh_env)
            os.environ["KERNEL_VERSION"] = "6.1"
            os.environ["KERNEL_VARIANT"] = "KSU"
            ctx = BuildContext.from_env(REPO_ROOT)
            ctx.ksu_tag_name = "v1.0"
            ctx.ksu_uapi_version = ""
            ctx.kbuild_log = klog
            finalize_version_display(ctx)
            self.assertEqual(ctx.variant_version_display, "v1.0 (32776)")
            self.assertIn("FINAL_KSU_VERSION_CODE=32776", gh_env.read_text(encoding="utf-8"))

    def test_susfs_input_hook_compat_and_deinline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            ksu_dir = tmp / "KernelSU"
            (ksu_dir / "kernel").mkdir(parents=True)
            ksud_c = ksu_dir / "kernel" / "ksud.c"
            ksud_c.write_text("void foo(void) {\n\tksu_stop_input_hook_runtime();\n}\n", encoding="utf-8")
            align_input_hook(ksu_dir)
            self.assertIn("(void)0;", ksud_c.read_text(encoding="utf-8"))

            (ksu_dir / "kernel" / "ksud.h").write_text("static inline void ksu_stop_input_hook_runtime(void) {}\n", encoding="utf-8")
            ksud_c.write_text("void foo(void) {\n\tksu_stop_input_hook_runtime();\n}\n", encoding="utf-8")
            align_input_hook(ksu_dir)
            self.assertIn("ksu_stop_input_hook_runtime();", ksud_c.read_text(encoding="utf-8"))

            in_patch = tmp / "in.patch"
            out_patch = tmp / "out.patch"
            in_patch.write_text(
                "diff --git a/security/selinux/hooks.c b/security/selinux/hooks.c\n"
                "--- a/security/selinux/hooks.c\n"
                "+++ b/security/selinux/hooks.c\n"
                "@@ -1,2 +1,3 @@\n"
                " a\n"
                "+#ifdef CONFIG_KSU_SUSFS\n"
                " b\n"
                "diff --git a/fs/stat.c b/fs/stat.c\n"
                "--- a/fs/stat.c\n"
                "+++ b/fs/stat.c\n"
                "@@ -1,2 +1,5 @@\n"
                " a\n"
                "+#ifdef CONFIG_KSU_SUSFS\n"
                "+susfs_handle_stat();\n"
                "+#endif\n"
                " b\n",
                encoding="utf-8",
            )
            deinline_patch(in_patch, out_patch)
            result = out_patch.read_text(encoding="utf-8")
            self.assertNotIn("security/selinux/hooks.c", result)
            self.assertIn("susfs_handle_stat();", result)

            elif_in = tmp / "elif_in.patch"
            elif_out = tmp / "elif_out.patch"
            elif_in.write_text(
                "diff --git a/fs/namei.c b/fs/namei.c\n"
                "--- a/fs/namei.c\n"
                "+++ b/fs/namei.c\n"
                "@@ -1,2 +1,7 @@\n"
                " a\n"
                "+#ifdef CONFIG_KSU_SUSFS\n"
                "+ksu_hook();\n"
                "+#elif defined(CONFIG_OTHER)\n"
                "+other_hook();\n"
                "+#endif\n"
                " b\n",
                encoding="utf-8",
            )
            deinline_patch(elif_in, elif_out)
            elif_res = elif_out.read_text(encoding="utf-8")
            self.assertNotIn("ksu_hook();", elif_res)
            self.assertIn("+#if defined(CONFIG_OTHER)", elif_res)
            self.assertIn("+other_hook();", elif_res)
            self.assertIn("+#endif", elif_res)

            ksrc = tmp / "ksrc"
            (ksrc / "fs").mkdir(parents=True)
            (ksrc / "fs" / "susfs.c").write_text("bool susfs_is_inode_sus_path(struct inode *inode) { return false; }\n", encoding="utf-8")
            ph_dir = ksu_dir / "kernel" / "feature"
            ph_dir.mkdir(parents=True)
            ph_c = ph_dir / "path_hide.c"
            decl = "extern bool susfs_is_fuse_dirent_sus_path(struct super_block *sb, u64 ino);\n"
            ph_c.write_text(decl, encoding="utf-8")
            align_fuse_dirent_hook(ksrc, ksu_dir)
            self.assertIn("static inline bool susfs_is_fuse_dirent_sus_path", ph_c.read_text(encoding="utf-8"))

            (ksrc / "fs" / "susfs.c").write_text("bool susfs_is_fuse_dirent_sus_path(struct super_block *sb, u64 ino) { return true; }\n", encoding="utf-8")
            ph_c.write_text(decl, encoding="utf-8")
            align_fuse_dirent_hook(ksrc, ksu_dir)
            self.assertIn("extern bool susfs_is_fuse_dirent_sus_path", ph_c.read_text(encoding="utf-8"))


class VerifyAndTelegramTests(_IsolatedEnvCase):
    def test_verify_build_pass_and_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            os.environ["KERNEL_VERSION"] = "6.1"
            os.environ["KERNEL_VARIANT"] = "KSU"
            os.environ["BUILD_SYSTEM"] = "Make - Neutron"
            os.environ["RUN_MODE"] = "Build"
            os.environ["DRY_RUN"] = "false"
            ctx = BuildContext.from_env(REPO_ROOT)
            ctx.sublevel = "195"
            ctx.localversion = "-android14-11-Luminaire"
            ctx.applied_patches = ["bore", "bbrv3"]
            ctx.expected_configs = {"CONFIG_KSU=y", "CONFIG_SCHED_BORE=y"}

            fake_out = tmp / "out"
            (fake_out / "include" / "config").mkdir(parents=True)
            (fake_out / "include" / "config" / "kernel.release").write_text("6.1.195-android14-11-Luminaire\n", encoding="utf-8")
            (fake_out / ".config").write_text("CONFIG_KSU=y\nCONFIG_SCHED_BORE=y\n", encoding="utf-8")
            (fake_out / "System.map").write_text(
                "ffffffff80000000 T sched_init_bore.llvm.1234\n"
                "ffffffff80000100 T tcp_bbr3_skb_marked_lost\n",
                encoding="utf-8",
            )

            orig_prop = BuildContext.out_dir
            BuildContext.out_dir = property(lambda self: fake_out)  # type: ignore[assignment]
            try:
                verify_build(ctx)
                (fake_out / ".config").write_text("CONFIG_KSU=y\n", encoding="utf-8")
                with self.assertRaises(LuminaireError):
                    verify_build(ctx)
            finally:
                BuildContext.out_dir = orig_prop  # type: ignore[assignment]

            kleaf_common = tmp / "bazel-bin" / "common"
            kleaf_out = kleaf_common / "kernel_aarch64"
            kleaf_cfg = kleaf_common / "kernel_aarch64_config" / "out_dir" / ".config"
            kleaf_cfg.parent.mkdir(parents=True)
            kleaf_cfg.write_text("CONFIG_DEBUG_INFO_BTF=y\n", encoding="utf-8")
            self.assertEqual(_find_kleaf_config(kleaf_out), kleaf_cfg)
            kleaf_rel = kleaf_common / "kernel_aarch64_config" / "out_dir" / "include" / "config" / "kernel.release"
            kleaf_rel.parent.mkdir(parents=True)
            kleaf_rel.write_text("6.1.195-android14-11-Luminaire\n", encoding="utf-8")
            self.assertEqual(_find_kleaf_release(kleaf_out), kleaf_rel)

    def test_telegram_payload_recursive_and_escaping(self) -> None:
        features = Features.load(REPO_ROOT)
        links = features.telegram_links()
        with tempfile.TemporaryDirectory() as tmp_str:
            stage = Path(tmp_str) / "nested"
            stage.mkdir()
            zip_file = stage / "Ak3-6.1.195-KSU+SUSFS-R1.zip"
            meta = {
                "variant": "KSU_SUSFS",
                "variant_version": "v1.0 (32776/12)",
                "susfs_version": "v2.4.0",
                "linux_ver": "6.1.195",
                "kernel_version": "6.1",
                "kernel_branch": "android14-6.1-lts",
                "kernel_source_owner": "chainonyourdoor",
                "kernel_source_repo": "LuminaireKernel-6.1",
                "compiler_string": "Neutron Clang 20.0.0",
                "lto_mode": "THIN",
                "addons": "rekernel,droidspaces,ntsync,mglru",
                "skipped_addons": "",
                "addon_versions": "rekernel=v1.0 + RKX v2.0,droidspaces=v1.0",
                "patch_versions": "bore=v7.0.1",
                "applied_patches": "bore,bbrv3",
                "skipped_patches": "",
            }
            with zipfile.ZipFile(zip_file, "w") as zf:
                zf.writestr("luminaire.json", json.dumps(meta))

            metas = load_metas(Path(tmp_str), features)
            self.assertEqual(len(metas), 1)
            expected = json.dumps({"include": [{"kernel_variant": "KSU", "susfs": True}]})
            assert_all_variants_staged(metas, expected)

            env = build_shared_env(metas, {"RUN_MODE": "Release", "TELEGRAM_GROUP": "LuminaireLab"})
            payload, specs = build_post_payload(metas, env, features, links, [REPO_ROOT / "release" / "telegram" / "banner" / "banner.png"])
            self.assertTrue(_code_block("Fix ```backticks```").startswith("````"))
            self.assertIn("LuminaireKernel-6.1.195", payload["markdown"])
            self.assertIn("v2.4.0", payload["markdown"])
            self.assertIn("https://t.me/DroidspacesCI", payload["markdown"])
            md = payload["markdown"]
            self.assertLess(md.index("<td>SuSFS</td>"), md.index("<td>Mountless Engine</td>"))
            self.assertLess(md.index("<td>Mountless Engine</td>"), md.index("<td>Droidspaces</td>"))
            self.assertEqual(len(specs), 2)


def _iter_tests(suite: unittest.TestSuite) -> list[unittest.TestCase]:
    cases: list[unittest.TestCase] = []
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            cases.extend(_iter_tests(item))
        else:
            cases.append(item)
    return cases


def run_selftest(root: Path | None = None) -> None:
    global REPO_ROOT
    if root is not None:
        REPO_ROOT = root

    loader = unittest.TestLoader()
    suite = unittest.TestSuite(
        loader.loadTestsFromTestCase(cls)
        for cls in (
            FeaturesAndContextTests,
            DefconfigAndCorePatchTests,
            PatchAndKsuTests,
            VerifyAndTelegramTests,
        )
    )
    cases = _iter_tests(suite)
    log(f"Luminaire self-test ({len(cases)} checks)")

    start = time.monotonic()
    failures: list[tuple[str, str]] = []
    for case in cases:
        name = case._testMethodName.removeprefix("test_")
        result = unittest.TestResult()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            case.run(result)
        if result.wasSuccessful():
            ok(name)
        else:
            print(f"{COLOR_RED}✗{COLOR_RESET} {name}", flush=True)
            for _, tb in result.failures + result.errors:
                failures.append((name, tb))

    elapsed = time.monotonic() - start
    if failures:
        for name, tb in failures:
            print(f"\n── {name}\n{tb.rstrip()}", flush=True)
        fail(f"{len(failures)}/{len(cases)} checks failed ({elapsed:.2f}s)")

    ok(f"{len(cases)}/{len(cases)} checks passed ({elapsed:.2f}s)")
