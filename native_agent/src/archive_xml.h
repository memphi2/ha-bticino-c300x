#ifndef C300X_ARCHIVE_XML_H
#define C300X_ARCHIVE_XML_H

typedef void (*archive_xml_start)(void *, const char *, const char **);
typedef void (*archive_xml_end)(void *, const char *);
typedef void (*archive_xml_chars)(void *, const char *, int);

/* Bounded, NUL-terminated input. 1 parsed, 0 invalid, -1 parser unavailable. */
int c300x_archive_xml(const char *xml, int len, void *reader, archive_xml_start start, archive_xml_end end);
int c300x_archive_xml_with_text(const char *xml, int len, void *reader, archive_xml_start start,
                                archive_xml_end end, archive_xml_chars chars);

#endif
