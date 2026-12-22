// Penerima LoRa -> Serial Monitor + upload ke Google Sheets (tanpa laptop)
// Board  : ESP32 (DevKit 30/38 pin)
// Library: LoRa (Sandeep Mistry). WiFi dan HTTPClient bawaan ESP32.
//
// Paket dari pemancar:
//   R,<row mentah, 16 kolom>   -> Sheet1
//   A,<rata-rata, 11 kolom>    -> Sheet2
// Penerima menambahkan di belakangnya: rssi,snr

#include <SPI.h>
#include <LoRa.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>

// ---------- Isi bagian ini ----------
const char* WIFI_SSID  = "Maulida";
const char* WIFI_PASS  = "allya123";
const char* SCRIPT_URL = "https://script.google.com/macros/s/AKfycbwrJFJVATzl4mfDX0mo7ZogRql2AkdlDFM_yeDlMXK3-lOiP2eAUEYixU-ogrDRAabq/exec";
const char* SCRIPT_KEY = "aquatrace";
// ------------------------------------

const int PIN_LORA_SCK  = 18;
const int PIN_LORA_MISO = 19;
const int PIN_LORA_MOSI = 23;
const int PIN_LORA_CS   = 5;
const int PIN_LORA_RST  = 14;  // ganti sesuai hasil tes continuity
const int PIN_LORA_DIO0 = -1;
const long LORA_FREQ = 433E6;  // harus satu pita dengan pemancar

const int PANJANG_BARIS = 200;
const int UKURAN_ANTREAN = 100;  // baris yang ditampung saat WiFi mati / upload lambat
QueueHandle_t antrean;

String urlEncode(const char* s) {
  String out;
  const char* hex = "0123456789ABCDEF";
  for (; *s; s++) {
    char c = *s;
    if (isalnum((unsigned char)c) || c == '-' || c == '_' || c == '.' || c == '~') {
      out += c;
    } else {
      out += '%';
      out += hex[(c >> 4) & 0x0F];
      out += hex[c & 0x0F];
    }
  }
  return out;
}

// true = baris selesai diurus (tersimpan, atau ditolak permanen)
bool kirim(const char* baris) {
  String url = String(SCRIPT_URL) + "?key=" + SCRIPT_KEY + "&data=" + urlEncode(baris);
  WiFiClientSecure klien;
  klien.setInsecure();  // tidak memeriksa sertifikat; cukup untuk keperluan praktikum
  HTTPClient http;
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setTimeout(10000);
  if (!http.begin(klien, url)) return false;
  int kode = http.GET();
  String isi = http.getString();
  http.end();

  if (kode == 200 && isi.startsWith("OK")) {
    Serial.println(F("Upload OK"));
    return true;
  }
  Serial.print(F("Upload gagal, http="));
  Serial.print(kode);
  Serial.print(F(" balasan="));
  Serial.println(isi.substring(0, 40));

  // Baris rusak tidak akan pernah diterima: buang agar antrean tidak macet
  return kode == 200 && (isi.startsWith("KOLOM") || isi.startsWith("JENIS"));
}

void uploadTask(void*) {
  char baris[PANJANG_BARIS];
  for (;;) {
    if (WiFi.status() != WL_CONNECTED) {
      vTaskDelay(pdMS_TO_TICKS(2000));
      continue;
    }
    if (xQueuePeek(antrean, baris, pdMS_TO_TICKS(1000)) == pdTRUE) {
      if (kirim(baris)) {
        xQueueReceive(antrean, baris, 0);
      } else {
        vTaskDelay(pdMS_TO_TICKS(3000));  // coba lagi, baris tetap di antrean
      }
    }
  }
}

// Hitungan paket hilang dipisah: indeks 0 = R, indeks 1 = A
unsigned long nomorTerakhir[2] = {0, 0}, diterima[2] = {0, 0}, hilang[2] = {0, 0};

void cetakPDR(const char* nama, int i) {
  unsigned long total = diterima[i] + hilang[i];
  Serial.printf("# %s: diterima=%lu hilang=%lu PDR=%.1f%%\n", nama,
                diterima[i], hilang[i], total ? 100.0 * diterima[i] / total : 0.0);
}

void setup() {
  Serial.begin(115200);
  delay(500);

  SPI.begin(PIN_LORA_SCK, PIN_LORA_MISO, PIN_LORA_MOSI, PIN_LORA_CS);
  LoRa.setPins(PIN_LORA_CS, PIN_LORA_RST, PIN_LORA_DIO0);
  if (!LoRa.begin(LORA_FREQ)) {
    Serial.println(F("LoRa GAGAL - cek wiring, RST, antena, dan frekuensi modul"));
    while (true) delay(1000);
  }
  LoRa.setSpreadingFactor(10);
  LoRa.setSignalBandwidth(125E3);
  LoRa.setCodingRate4(5);
  LoRa.enableCrc();

  antrean = xQueueCreate(UKURAN_ANTREAN, PANJANG_BARIS);

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASS);

  xTaskCreatePinnedToCore(uploadTask, "upload", 10240, nullptr, 1, nullptr, 0);

  Serial.println(F("LoRa OK, menunggu paket..."));
}

void loop() {
  // Kirim karakter apa saja di Serial Monitor untuk melihat PDR
  if (Serial.available()) {
    while (Serial.available()) Serial.read();
    cetakPDR("Mentah", 0);
    cetakPDR("Rata-rata", 1);
    for (int i = 0; i < 2; i++) nomorTerakhir[i] = diterima[i] = hilang[i] = 0;
  }

  if (LoRa.parsePacket() == 0) return;

  char baris[PANJANG_BARIS];
  int n = 0;
  while (LoRa.available()) {
    char c = (char)LoRa.read();
    if (c != '\r' && c != '\n' && n < PANJANG_BARIS - 20) baris[n++] = c;
  }
  baris[n] = 0;

  // Hanya terima paket berawalan "R," atau "A,"
  if ((baris[0] != 'R' && baris[0] != 'A') || baris[1] != ',') {
    Serial.println(F("Paket tidak dikenal, diabaikan"));
    return;
  }
  int i = (baris[0] == 'A') ? 1 : 0;

  // Kolom terakhir dari pemancar = nomor urut
  char* koma = strrchr(baris, ',');
  unsigned long no = strtoul(koma + 1, nullptr, 10);
  if (nomorTerakhir[i] != 0 && no > nomorTerakhir[i]) hilang[i] += no - nomorTerakhir[i] - 1;
  nomorTerakhir[i] = no;
  diterima[i]++;

  snprintf(baris + n, PANJANG_BARIS - n, ",%d,%.1f", LoRa.packetRssi(), LoRa.packetSnr());
  Serial.println(baris);

  if (xQueueSend(antrean, baris, 0) != pdTRUE) {  // antrean penuh: buang yang terlama
    char buang[PANJANG_BARIS];
    xQueueReceive(antrean, buang, 0);
    xQueueSend(antrean, baris, 0);
  }
}