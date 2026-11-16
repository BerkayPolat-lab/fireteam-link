// Placeholder entry point so the gateway firmware builds in CI.
// Replace with the real implementation (see docs/plan.md).
#include <Arduino.h>

void setup() {
  Serial.begin(115200);
}

void loop() {
  delay(1000);
}
