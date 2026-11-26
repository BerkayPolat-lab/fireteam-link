# Health record shared by both boards (decision 0030).
idf_component_register(SRCS "fl_health.c"
                       INCLUDE_DIRS "include"
                       PRIV_REQUIRES esp_system esp_timer)
