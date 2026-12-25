# Luminaire Protocol

Modular Android GKI kernel build framework powered by a pure-stdlib Python CLI and GitHub Actions.

## Highlights

- **Multi-version GKI:** Supports Linux `5.10`, `5.15`, `6.1`, `6.6`, and `6.12` (Android 12–16).
- **Dual Build Systems:** Builds with **Kleaf (AOSP)** or **Make** (AOSP, Cirrus, Neutron, WeebX, ZyC Clang) across `NONE`, `THIN`, and `FULL` LTO modes with full KMI and BTF preserved.
- **Root Solutions:** Integrates KernelSU, KowSU, KernelSU-Next, SukiSU-Nova, BakaSU, FinaSU, MidoriSU (with optional SuSFS), and Vanilla.
- **Feature-First Architecture:** Self-contained plugins under `features/` and target profiles under `devices/` with automatic registry discovery and zero hardcoded feature lists in the core engine.
- **Built-In Verification:** Post-build checks validate `kernel.release`, final `.config` options, and `System.map` symbol probes, alongside a local CLI self-test suite.

## Structure

```text
├── .github/        # Workflows (build, cache keep-alive) and composite actions
├── luminaire/      # Core Python CLI engine (setup, build, ksu, kernel, release, selftest)
├── features/       # Self-contained plugins (patches/, addons/, ksu/) with meta.json & README
├── devices/        # Target device profiles and device-specific patches (duchamp/, onyx/)
├── kernel/         # Global kernel data (versions.json, luminaire.fragment, kabi/, manifests/)
└── release/        # Release packaging assets
```

## Usage

- **CI Build:** Trigger **Luminaire Builder** from the repository **Actions** tab and pick the target device, build system, kernel version, root solutions, addons, and LTO mode.
- **Self-Test:** Validate manifests, registry discovery, defconfig/branding helpers, and packaging locally:
  ```bash
  python3 -m luminaire check
  ```

## Credits

- [KernelSU](https://github.com/tiann/KernelSU)
- [KowSU](https://github.com/KOWX712/KernelSU)
- [KernelSU-Next](https://github.com/pershoot/KernelSU-Next)
- [SukiSU-Nova](https://github.com/SukiSU-Nova/SukiSU-Nova)
- [BakaSU](https://github.com/Baka-SU/BakaSU)
- [FinaSU](https://github.com/LyraVoid/FinaSU)
- [MidoriSU](https://github.com/midori01/KernelSU)
- [SuSFS](https://gitlab.com/simonpunk/susfs4ksu)
- [SuSFS for KernelSU-Next](https://gitlab.com/pershoot/susfs4ksu)

### Patches

- BORE, ADIOS and Reflex by Masahito Suzuki (firelzrd)
- le9uo by Masahito Suzuki (firelzrd), forked from le9 by hakavlad
- Kcompressd by Qun-Wei Lin (MediaTek)
- BBRv3 by Google, backport by fatalcoder524 (WildKernels/kernel_patches)
- BBG by vc-teahouse (Baseband-guard)
- KaBI patches by lateautumn233 and nullptr-t-oss

### Addons

- NoMount by maxsteeel
- Droidspaces by ravindu644
- RKP Boot State Green (RkpScope) by midori01
- Re:Kernel by Sakion-Team, Re:Kernel-X by myflavor
- NTSync by Elizabeth Figura (CodeWeavers), GKI backport by luigimak and fatalcoder524
- MGLRU from the Linux kernel

## License

GPL-3.0-or-later, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
Kernel patches and kernel-side sources keep their original licenses.
