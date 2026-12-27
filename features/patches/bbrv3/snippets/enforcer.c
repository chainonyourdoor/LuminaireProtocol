
/* ======================================================
 * Luminaire: BBRv3 default-congestion enforcer
 * ====================================================== */
#ifdef @KCONFIG@
#include <linux/workqueue.h>

#define LUMINAIRE_BBR3_ENFORCE_TRIES 5

static struct delayed_work luminaire_bbr3_enforce_work;
static int luminaire_bbr3_enforce_count;

static void luminaire_bbr3_enforce_fn(struct work_struct *work)
{
	tcp_set_default_congestion_control(&init_net, "@ALGORITHM@");
	if (++luminaire_bbr3_enforce_count < LUMINAIRE_BBR3_ENFORCE_TRIES)
		schedule_delayed_work(&luminaire_bbr3_enforce_work, 20 * HZ);
}

static int __init luminaire_bbr3_enforce_init(void)
{
	INIT_DELAYED_WORK(&luminaire_bbr3_enforce_work, luminaire_bbr3_enforce_fn);
	schedule_delayed_work(&luminaire_bbr3_enforce_work, 20 * HZ);
	return 0;
}
late_initcall(luminaire_bbr3_enforce_init);
#endif /* @KCONFIG@ */
