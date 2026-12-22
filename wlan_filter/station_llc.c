// SPDX-License-Identifier: GPL-2.0-only
// Copyright 2026 ha-bticino-c300x contributors
#include <linux/module.h>
#include <linux/netdevice.h>
#include <linux/netfilter.h>
#include <linux/skbuff.h>

#include "xid.h"

static bool attached;
module_param(attached, bool, 0444);
MODULE_PARM_DESC(attached, "WLAN ingress hook registered");

static unsigned int ingress(void *priv, struct sk_buff *skb,
                            const struct nf_hook_state *state)
{
    unsigned char buf[3];
    const unsigned char *p;

    if (skb->protocol != htons(ETH_P_802_2))
        return NF_ACCEPT;
    p = skb_header_pointer(skb, 0, sizeof(buf), buf);
    return p && station_xid_response(p, sizeof(buf)) ? NF_DROP : NF_ACCEPT;
}

static struct nf_hook_ops filter = {
    .hook = ingress,
    .pf = NFPROTO_NETDEV,
    .hooknum = NF_NETDEV_INGRESS,
};

/* Notifiers run under RTNL. Never veto registration of a WLAN device. */
static int device_changed(struct notifier_block *nb, unsigned long event, void *ptr)
{
    struct net_device *dev = netdev_notifier_info_to_dev(ptr);

    if (filter.dev == dev && (event == NETDEV_UNREGISTER ||
        (event == NETDEV_CHANGENAME && strcmp(dev->name, "wlan0")))) {
        attached = false;
        nf_unregister_net_hook(dev_net(dev), &filter);
        filter.dev = NULL;
    }
    if (!filter.dev && (event == NETDEV_REGISTER || event == NETDEV_UP ||
        event == NETDEV_CHANGENAME) && !strcmp(dev->name, "wlan0")) {
        filter.dev = dev;
        if (nf_register_net_hook(dev_net(dev), &filter))
            filter.dev = NULL;
        else
            attached = true;
    }
    return NOTIFY_DONE;
}

static struct notifier_block observer = { .notifier_call = device_changed };

static int __init station_start(void)
{
    return register_netdevice_notifier(&observer);
}

static void __exit station_stop(void)
{
    /* Unregistration sends NETDEV_UNREGISTER for remaining devices. */
    unregister_netdevice_notifier(&observer);
}

module_init(station_start);
module_exit(station_stop);
MODULE_LICENSE("GPL v2");
MODULE_DESCRIPTION("WLAN LLC XID response filter");
MODULE_VERSION("1.0");
