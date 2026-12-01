/* Identity and settings from the read-only fl_keys partition (decisions 0007 and 0040). */
#ifndef PROVISIONING_H
#define PROVISIONING_H

#include "fl_tracker/core.h"

/* Fills the identity part of `cfg` (provisioned, net_id, dev_id, key_ver, key, relay_enabled).
 * A missing partition or key, or an out-of-range value, leaves `cfg->provisioned` false; the core
 * then shows "Not provisioned" and never transmits. Returns a short reason for the boot record. */
const char *provisioning_load(fl_core_config_t *cfg);

#endif /* PROVISIONING_H */
