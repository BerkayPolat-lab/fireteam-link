/* Framing vector checks shared by p2_framing and p3_common_vectors. */
#ifndef FRAMING_VECTORS_H
#define FRAMING_VECTORS_H

#include "cJSON.h"

/* Every "encode" vector encodes to its bytes and decodes back. */
void fl_framing_check_encode_vectors(const cJSON *frames_json);
/* Every "stream" vector yields its frames and decoder statistics. */
void fl_framing_check_stream_vectors(const cJSON *frames_json);

#endif /* FRAMING_VECTORS_H */
