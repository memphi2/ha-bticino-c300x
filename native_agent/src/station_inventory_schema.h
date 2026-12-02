#ifndef C300X_STATION_INVENTORY_SCHEMA_H
#define C300X_STATION_INVENTORY_SCHEMA_H

enum inventory_address { NO_ADDRESS, RAW_WHERE, PLACE_WHERE };
struct inventory_class {
    unsigned id;
    const char *type;
    enum inventory_address address;
};

const struct inventory_class *c300x_inventory_class(const char *id, unsigned parent);
/* Positive: public subtype. Zero: absent or identical. Negative: unclassified. */
int c300x_inventory_variant(unsigned id, const char *cid);

#endif
