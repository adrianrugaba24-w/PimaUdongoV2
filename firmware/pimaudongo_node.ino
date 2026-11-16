/*
 * pimaudongo_node.ino — a soil node that posts six values.
 *
 * What it sends, and nothing else:
 *
 *     {node_id, ts, ph, ec_dsm, moisture_pct, temp_c}
 *
 * Four probes, four reasons:
 *
 *   moisture   capacitive soil-moisture probe v1.2, analog, 3.3 V rail
 *   temp_c     DS18B20 in a waterproof sheath, OneWire, 12-bit
 *   ph         glass electrode through a high-impedance buffer board, analog
 *   ec_dsm     two-electrode conductivity probe, AC excitation, analog
 *
 * There is no NPK prong in the stack, on purpose.  The cheap three-prong probes
 * sold as NPK meters measure electrical conductivity and report it as three
 * numbers; adding one would put a fabricated measurement into the store.  Nutrient
 * availability is not measured by this device.
 *
 * Calibration is a real step, not an afterthought.  A pH electrode that has not
 * been dipped in buffers, or an EC probe that has not been dipped in a standard
 * solution, drifts, and the server refuses readings from a node with no
 * calibration record.  Fill in the constants below from your own buffer readings
 * and post the same numbers to POST /api/hw/calibration so the record exists.
 *
 * Board: ESP32 (WiFi + HTTPClient).  Everything board-specific is in one block so
 * an ESP8266 or an Uno with a network shield can be substituted.
 *
 * This sketch contains no decision logic for the farmer: it reports, and the
 * server decides what may be said about the report.
 */

#include <WiFi.h>            // ESP8266: <ESP8266WiFi.h>
#include <HTTPClient.h>
#include <OneWire.h>
#include <DallasTemperature.h>

// ---------------------------------------------------------------- settings ---
const char* WIFI_SSID      = "your-network";
const char* WIFI_PASSWORD  = "your-password";

const char* SERVER_URL     = "http://192.168.1.20:8000/api/telemetry";
const char* NODE_TOKEN     = "demo-node";        // set PIMA_NODE_TOKEN to match
const char* NODE_ID        = "mukono-a1";
const uint32_t POST_EVERY_MS = 15UL * 60UL * 1000UL;   // a reading every 15 min

// ------------------------------------------------------------------- pins ---
const int PIN_MOISTURE = 34;      // ADC1 channel, input only
const int PIN_PH       = 35;      // ADC1 channel, input only
const int PIN_EC       = 32;      // ADC1 channel
const int PIN_ONEWIRE  = 4;       // DS18B20 data line, 4.7k pull-up to 3.3 V

// ------------------------------------------------------------ calibration ---
// Two-point linear fit per channel: raw ADC -> engineering unit.
// Replace the zeros below with measurements from buffers and standards.  While
// they are zero the device posts what the probes say and nothing more.
struct Line { float raw_low, unit_low, raw_high, unit_high; };

Line PH_CAL  = {0.0f, 4.01f, 0.0f, 6.86f};   // pH 4.01 and 6.86 buffers
Line EC_CAL  = {0.0f, 0.0f,  0.0f, 1.413f};  // dry point and 1413 uS/cm standard
// Moisture: the probe's own endpoints, from its datasheet and a dry/soaked pair.
const float MOISTURE_RAW_DRY  = 3200.0f;     // in air
const float MOISTURE_RAW_WET  = 1200.0f;     // in water

// ---------------------------------------------------------------- reading ---
OneWire oneWire(PIN_ONEWIRE);
DallasTemperature ds18b20(&oneWire);

float unitFromLine(const Line& cal, float raw) {
  if (cal.raw_high == cal.raw_low) return NAN;   // not calibrated yet
  float slope = (cal.unit_high - cal.unit_low) / (cal.raw_high - cal.raw_low);
  return cal.unit_low + slope * (raw - cal.raw_low);
}

float medianOf(int pin, int samples = 15) {
  const int MAX = 31;
  if (samples > MAX) samples = MAX;
  int values[MAX];
  for (int i = 0; i < samples; i++) {
    values[i] = analogRead(pin);
    delay(8);
  }
  // insertion sort: the window is tiny and the order matters more than the speed
  for (int i = 1; i < samples; i++) {
    int key = values[i], j = i - 1;
    while (j >= 0 && values[j] > key) { values[j + 1] = values[j]; j--; }
    values[j + 1] = key;
  }
  return (float)values[samples / 2];
}

float readMoisturePercent() {
  float raw = medianOf(PIN_MOISTURE);
  float pct = (MOISTURE_RAW_DRY - raw) * 100.0f /
              (MOISTURE_RAW_DRY - MOISTURE_RAW_WET);
  if (pct < 0.0f) pct = 0.0f;
  if (pct > 100.0f) pct = 100.0f;
  return pct;
}

float readTemperatureC() {
  ds18b20.requestTemperatures();
  float c = ds18b20.getTempCByIndex(0);
  if (c == DEVICE_DISCONNECTED_C) return NAN;
  return c;
}

float readPh() {
  float raw = medianOf(PIN_PH);
  float ph = unitFromLine(PH_CAL, raw);
  if (isnan(ph)) return NAN;
  // The probe cannot measure outside its own physical range; posting a value
  // there would only earn a 422 from the server.
  if (ph < 0.0f || ph > 14.0f) return NAN;
  return ph;
}

float readEcDsM() {
  float raw = medianOf(PIN_EC);
  float ec = unitFromLine(EC_CAL, raw);
  if (isnan(ec) || ec < 0.0f) return NAN;
  return ec;
}

// ------------------------------------------------------------------- post ---
String isoNow() {
  // The server stamps arrival time itself; this is the device's own clock, kept
  // for ordering when packets queue behind a dropped connection.
  struct tm t;
  if (!getLocalTime(&t, 100)) return "";
  char buf[25];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &t);
  return String(buf);
}

bool postReading() {
  float moisture = readMoisturePercent();
  float temp     = readTemperatureC();
  float ph       = readPh();
  float ec       = readEcDsM();

  if (isnan(moisture) || isnan(temp) || isnan(ph) || isnan(ec)) {
    Serial.println("a probe returned nothing usable; packet not sent");
    return false;
  }

  char body[256];
  snprintf(body, sizeof(body),
           "{\"node_id\":\"%s\",\"ts\":\"%s\",\"ph\":%.2f,\"ec_dsm\":%.3f,"
           "\"moisture_pct\":%.1f,\"temp_c\":%.2f}",
           NODE_ID, isoNow().c_str(), ph, ec, moisture, temp);

  HTTPClient http;
  http.begin(SERVER_URL);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Pima-Token", NODE_TOKEN);
  int code = http.POST((uint8_t*)body, strlen(body));
  String reply = http.getString();
  http.end();

  Serial.printf("%d %s\n", code, reply.c_str());
  // 422 means a value was outside a physical limit: log it, do not retry blindly.
  // 401/403 means the key is wrong: fix the key, not the payload.
  return code == 200;
}

// ------------------------------------------------------------------ setup ---
void setup() {
  Serial.begin(115200);
  delay(200);
  analogReadResolution(12);
  ds18b20.begin();

  Serial.printf("DS18B20 found: %d\n", ds18b20.getDeviceCount());
  if (PH_CAL.raw_high == PH_CAL.raw_low) {
    Serial.println("pH is not calibrated: readings will be refused by the server");
  }
  if (EC_CAL.raw_high == EC_CAL.raw_low) {
    Serial.println("EC is not calibrated: readings will be refused by the server");
  }

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  int tries = 0;
  while (WiFi.status() != WL_CONNECTED && tries++ < 40) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("no network; the node keeps trying before each post");
  }
  configTime(0, 0, "pool.ntp.org");
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) {
    WiFi.reconnect();
    delay(5000);
  }
  postReading();
  delay(POST_EVERY_MS);
}
