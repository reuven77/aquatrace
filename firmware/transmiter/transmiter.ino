// Monitoring kualitas air - PEMANCAR
// Sensor : TDS, Turbidity, DS18B20, GPS P25 Pro (UBX)
// Alur   : data mentah (row) tiap 5 detik -> disimpan di SD card saja
//          rata-rata row tiap 10 menit     -> dikirim lewat LoRa (RFM95W) saja
//          Serial Monitor menampilkan keduanya untuk pemantauan
// Kalibrasi awal (tiap kali menyala): baseline turbidity di air jernih/air acuan
// TDS dikalibrasi dengan rumus regresi terhadap TDS meter, lalu dikonversi ke EC
// Board  : Arduino Uno
// Library (Library Manager): OneWire, DallasTemperature, AltSoftSerial, LoRa (Sandeep Mistry)
// SPI dan SD sudah bawaan Arduino IDE.
//
// Pin:
//   SD card   : CS D4 | SCK D13, MISO D12, MOSI D11 (SPI bersama LoRa) | VCC 5V, GND
//   LoRa      : CS D10, RST D3, DIO0 D2 (opsional) | SCK/MISO/MOSI = D13/D12/D11 | VIN 5V, GND
//   GPS       : TX GPS -> D8, RX GPS -> D9 (tidak wajib disambung) | VCC 5V, GND
//   DS18B20   : DATA D5 (pull-up 4.7k ke VCC) | VCC 5V, GND
//   TDS       : AOUT A0 | VCC 5V, GND
//   Turbidity : AOUT A1 | VCC 5V, GND
// Semua GND harus disambung jadi satu. PASANG ANTENA LoRa sebelum menyalakan.

#include <SPI.h>
#include <SD.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <AltSoftSerial.h>
#include <LoRa.h>

// Satu row data sensor
struct Baris {
  float suhu, tdsVolt, tdsMentah, tds, ec25, ec, turbVolt, turbNtu;
};

// ---------------------------------------------------------------
// Pengaturan
// ---------------------------------------------------------------

const uint8_t PIN_SD_CS = 4;
const uint8_t PIN_DS18B20 = 5;
const uint8_t PIN_TDS = A0;
const uint8_t PIN_TURB = A1;

const int PIN_LORA_CS = 10;
const int PIN_LORA_RST = 3;
const int PIN_LORA_DIO0 = 2;
const long LORA_FREQ = 433E6;  // AS923 (Indonesia); sesuaikan dengan versi modul. Harus sama dengan penerima
const int LORA_TX_POWER = 17;  // dBm (2-20)

const float VREF = 5.0;
const unsigned long INTERVAL_MS = 30000;     // ambil 1 row setiap 5 detik
const unsigned long WINDOW_MS   = 600000UL; // rata-rata dan kirim LoRa setiap 10 menit
const uint8_t N_SAMPLE = 15;                // jumlah sampel ADC per pembacaan
const char FILE_NAME[] = "AIR_RAW_NEW.CSV";     // data row mentah (format nama file 8.3)
const int OFFSET_JAM = 7;                   // zona waktu kolom "waktu": WIB = UTC+7
const unsigned long GPS_BAUD = 115200;

// Kalibrasi awal turbidity: rata-rata tegangan selama CAL_DETIK detik menjadi baseline (NTU = 0)
// Sensor harus sudah tercelup di air jernih/air acuan saat Arduino dinyalakan.
const unsigned long CAL_DETIK = 300UL;  // 5 menit
const float V_JERNIH_DEFAULT = 4.5;   // dipakai jika kalibrasi awal gagal (tegangan di luar akal)
const float V_KERUH    = 1.0;         // tegangan air paling keruh
const float NTU_JERNIH = 0;
const float NTU_KERUH  = 100;         // skala 0-100

// Kalibrasi TDS (regresi terhadap TDS meter): tds_kal = TDS_A x tds_mentah + TDS_B
const float TDS_A = 0.630;
const float TDS_B = 14.71;

// Konversi TDS -> EC. Faktor 0,5 sama dengan TDS meter acuan: EC25 (uS/cm) = TDS / 0,5
const float TDS_FAKTOR = 0.5;
const float EC_KOEF_SUHU = 0.02;      // koefisien suhu EC: 2% per derajat C

float vJernih = V_JERNIH_DEFAULT;     // diisi ulang oleh kalibrasiAwal()

OneWire oneWire(PIN_DS18B20);
DallasTemperature ds18b20(&oneWire);
AltSoftSerial gps;  // Uno: RX = D8, TX = D9

unsigned long nomor = 0;
unsigned long tTerakhir = 0;   // waktu row terakhir diambil
unsigned long tWindow = 0;     // awal jendela rata-rata 10 menit
unsigned long nWindow = 0;     // nomor kiriman LoRa
bool sdOk = false;
bool loraOk = false;

// ---------------------------------------------------------------
// GPS: parser pesan UBX NAV-PVT (92 byte)
// Modul P25 Pro mengirim pesan ini dengan id 0x00 dan checksum yang tidak standar,
// jadi pesan diterima berdasarkan pemeriksaan kewajaran isi, bukan checksum.
// ---------------------------------------------------------------

const uint16_t PVT_LEN = 92;
uint8_t pvt[PVT_LEN];
uint8_t stState = 0;
uint16_t stIdx = 0, stLen = 0;
uint8_t msgCls, msgId;

unsigned long lastPvtMs = 0;  // millis() saat pesan valid terakhir diterima
uint16_t gYear;
uint8_t gMon, gDay, gHour, gMin, gSec;
bool gTimeOk = false, gFixOk = false;
uint8_t gFixType = 0, gSat = 0;
int32_t gLat = 0, gLon = 0, gAltMm = 0;
unsigned long gEpoch = 0, gEpochRefMs = 0;  // waktu GPS (detik sejak 1970, UTC) dan millis() saat diterima
bool gEpochOk = false;

uint16_t ubxU16(uint8_t o) {
  return pvt[o] | ((uint16_t)pvt[o + 1] << 8);
}

int32_t ubxI32(uint8_t o) {
  return (int32_t)((uint32_t)pvt[o] | ((uint32_t)pvt[o + 1] << 8) |
                   ((uint32_t)pvt[o + 2] << 16) | ((uint32_t)pvt[o + 3] << 24));
}

// Hari sejak 1970-01-01 dari tanggal kalender
long hariDariTanggal(int y, int m, int d) {
  if (m <= 2) y--;
  long era = y / 400;
  long yoe = y - era * 400;
  long doy = (153L * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  long doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return era * 146097L + doe - 719468L;
}

// Kebalikannya: hari sejak 1970-01-01 menjadi tahun, bulan, tanggal
void tanggalDariHari(long z, int &y, int &m, int &d) {
  z += 719468L;
  long era = z / 146097L;
  long doe = z - era * 146097L;
  long yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
  long doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
  long mp = (5 * doy + 2) / 153;
  d = doy - (153 * mp + 2) / 5 + 1;
  m = mp < 10 ? mp + 3 : mp - 9;
  y = yoe + era * 400 + (m <= 2);
}

// GPS dianggap siap jika data masih baru, sudah fix, dan waktunya valid
bool gpsSiap() {
  return lastPvtMs != 0 && (millis() - lastPvtMs) < 3000 && gFixOk && gTimeOk;
}

bool pvtMasukAkal() {
  uint16_t y = ubxU16(4);
  if (y < 2024 || y > 2099) return false;
  if (pvt[6] < 1 || pvt[6] > 12) return false;
  if (pvt[7] < 1 || pvt[7] > 31) return false;
  if (pvt[8] > 23 || pvt[9] > 59 || pvt[10] > 60) return false;
  if (pvt[20] > 5) return false;
  int32_t lat = ubxI32(28), lon = ubxI32(24);
  if (lat < -900000000L || lat > 900000000L) return false;
  if (lon < -1800000000L || lon > 1800000000L) return false;
  return true;
}

void parsePvt() {
  gYear = ubxU16(4);
  gMon = pvt[6];
  gDay = pvt[7];
  gHour = pvt[8];
  gMin = pvt[9];
  gSec = pvt[10];
  gTimeOk = (pvt[11] & 0x03) == 0x03;  // validDate + validTime
  gFixType = pvt[20];
  gFixOk = gFixType >= 2;
  gSat = pvt[23];
  gLon = ubxI32(24);
  gLat = ubxI32(28);
  gAltMm = ubxI32(36);  // tinggi di atas permukaan laut (mm)
  if (gTimeOk) {        // simpan waktu GPS sebagai acuan jam
    gEpoch = (unsigned long)hariDariTanggal(gYear, gMon, gDay) * 86400UL +
             (unsigned long)gHour * 3600UL + (unsigned long)gMin * 60UL + gSec;
    gEpochRefMs = millis();
    gEpochOk = true;
  }
  lastPvtMs = millis();
}

void ubxByte(uint8_t b) {
  switch (stState) {
    case 0: if (b == 0xB5) stState = 1; break;
    case 1: stState = (b == 0x62) ? 2 : (b == 0xB5 ? 1 : 0); break;
    case 2: msgCls = b; stState = 3; break;
    case 3: msgId = b; stState = 4; break;
    case 4: stLen = b; stState = 5; break;
    case 5:
      stLen |= (uint16_t)b << 8;
      if (msgCls == 0x01 && (msgId == 0x07 || msgId == 0x00) && stLen == PVT_LEN) {
        stIdx = 0;
        stState = 6;
      } else {
        stState = 0;
      }
      break;
    case 6:
      pvt[stIdx++] = b;
      if (stIdx >= PVT_LEN) {
        if (pvtMasukAkal()) parsePvt();
        stState = 7;
      }
      break;
    case 7: stState = 8; break;  // lewati 2 byte checksum
    case 8: stState = 0; break;
  }
}

void pumpGps() {
  while (gps.available()) ubxByte((uint8_t)gps.read());
}

// Pengganti delay(): tetap membaca GPS selama menunggu
void jeda(unsigned long ms) {
  unsigned long t = millis();
  while (millis() - t < ms) pumpGps();
}

// ---------------------------------------------------------------
// Sensor
// ---------------------------------------------------------------

// Median dari N_SAMPLE pembacaan ADC agar stabil terhadap noise
int bacaMedian(uint8_t pin) {
  int buf[N_SAMPLE];
  for (uint8_t i = 0; i < N_SAMPLE; i++) {
    buf[i] = analogRead(pin);
    jeda(10);
  }
  for (uint8_t i = 0; i < N_SAMPLE - 1; i++) {
    for (uint8_t j = 0; j < N_SAMPLE - i - 1; j++) {
      if (buf[j] > buf[j + 1]) {
        int t = buf[j];
        buf[j] = buf[j + 1];
        buf[j + 1] = t;
      }
    }
  }
  return buf[N_SAMPLE / 2];
}




// Penjumlah untuk rata-rata satu jendela (10 menit)
float sSuhu = 0, sTds = 0, sEc25 = 0, sEc = 0, sTurbVolt = 0, sTurbNtu = 0;
int64_t sLat = 0, sLon = 0;
uint16_t nRow = 0, nFix = 0;

float hitungTdsMentah(float volt, float suhu) {
  float koef = 1.0 + 0.02 * (suhu - 25.0);  // kompensasi suhu
  float vc = volt / koef;
  float tds = (133.42 * vc * vc * vc - 255.86 * vc * vc + 857.39 * vc) * 0.5;
  return tds < 0 ? 0 : tds;
}

float kalibrasiTds(float mentah) {
  float t = TDS_A * mentah + TDS_B;
  return t < 0 ? 0 : t;
}

// EC pada suhu acuan 25 C (uS/cm)
float hitungEc25(float tdsKal) {
  return tdsKal / TDS_FAKTOR;
}

// EC pada suhu terukur (uS/cm), memakai suhu dari DS18B20
float hitungEcAktual(float ec25, float suhu) {
  return ec25 * (1.0 + EC_KOEF_SUHU * (suhu - 25.0));
}

float hitungNtu(float volt) {
  float ntu = (vJernih - volt) * (NTU_KERUH - NTU_JERNIH) / (vJernih - V_KERUH) + NTU_JERNIH;
  if (ntu < NTU_JERNIH) ntu = NTU_JERNIH;
  if (ntu > NTU_KERUH) ntu = NTU_KERUH;
  return ntu;
}

// Kalibrasi awal: baseline turbidity (air jernih = 0)
void kalibrasiAwal() {
  Serial.println(F("Kalibrasi awal turbidity: pastikan sensor di air jernih/air acuan..."));
  unsigned long t0 = millis();
  float sum = 0;
  uint16_t n = 0;
  while (millis() - t0 < CAL_DETIK * 1000UL) {
    sum += bacaMedian(PIN_TURB) * VREF / 1024.0;
    n++;
  }
  float v = sum / n;
  if (v > V_KERUH + 0.5 && v <= VREF) {
    vJernih = v;
    Serial.print(F("Kalibrasi OK: V_jernih = "));
  } else {
    vJernih = V_JERNIH_DEFAULT;
    Serial.print(F("Kalibrasi GAGAL (tegangan tidak wajar), pakai default. Terbaca = "));
  }
  Serial.println(v, 3);
}

// ---------------------------------------------------------------
// Output CSV
// ---------------------------------------------------------------

void tulisDerajat(Print &p, int32_t v) {
  char buf[16];
  bool neg = v < 0;
  uint32_t a = neg ? (uint32_t)(-v) : (uint32_t)v;
  snprintf(buf, sizeof(buf), "%s%lu.%06lu", neg ? "-" : "",
           (unsigned long)(a / 10000000UL), (unsigned long)((a % 10000000UL) / 10));
  p.print(buf);
}

// Waktu dari GPS; di antara pesan GPS dijalankan oleh millis(). Kosong jika GPS belum pernah memberi waktu.
void tulisWaktu(Print &p) {
  if (!gEpochOk) return;
  char buf[24];
  unsigned long t = gEpoch + (millis() - gEpochRefMs) / 1000UL +
                    (unsigned long)(OFFSET_JAM * 3600L);
  int yy, mm, dd;
  tanggalDariHari((long)(t / 86400UL), yy, mm, dd);
  unsigned long sod = t % 86400UL;
  snprintf(buf, sizeof(buf), "%04d-%02d-%02d %02d:%02d:%02d", yy, mm, dd,
           (int)(sod / 3600UL), (int)((sod % 3600UL) / 60UL), (int)(sod % 60UL));
  p.print(buf);
}

// Row mentah (SD card dan Serial)
// waktu,waktu_ms,lat,lon,sat,fix,suhu_c,tds_mentah,tds_ppm,ec25_us,ec_us,tds_volt,turb_v0,turb_volt,turb_ntu,nomor
void tulisBaris(Print &p, const Baris &b) {
  bool fresh = (lastPvtMs != 0) && (millis() - lastPvtMs < 3000);
  bool fix = fresh && gFixOk;

  tulisWaktu(p); p.print(',');
  p.print(tTerakhir); p.print(',');
  if (fix) {
    tulisDerajat(p, gLat); p.print(',');
    tulisDerajat(p, gLon); p.print(',');
  } else {
    p.print(",,");  // lat, lon kosong jika belum fix
  }
  p.print(fresh ? gSat : 0); p.print(',');
  p.print(fresh ? gFixType : 0); p.print(',');

  p.print(b.suhu, 2); p.print(',');
  p.print(b.tdsMentah, 1); p.print(',');
  p.print(b.tds, 1); p.print(',');
  p.print(b.ec25, 1); p.print(',');
  p.print(b.ec, 1); p.print(',');
  p.print(b.tdsVolt, 3); p.print(',');
  p.print(vJernih, 3); p.print(',');
  p.print(b.turbVolt, 3); p.print(',');
  p.print(b.turbNtu, 1); p.print(',');
  p.println(nomor);
}

// Rata-rata 10 menit (LoRa dan Serial)
// waktu,lat,lon,n_row,suhu_c,tds_ppm,ec25_us,ec_us,turb_volt,turb_ntu,kiriman
void tulisRataRata(Print &p) {
  float n = (float)nRow;
  tulisWaktu(p); p.print(',');
  if (nFix > 0) {  // posisi = rata-rata titik GPS selama jendela
    tulisDerajat(p, (int32_t)(sLat / nFix)); p.print(',');
    tulisDerajat(p, (int32_t)(sLon / nFix)); p.print(',');
  } else {
    p.print(",,");
  }
  p.print(nRow); p.print(',');
  p.print(sSuhu / n, 2); p.print(',');
  p.print(sTds / n, 1); p.print(',');
  p.print(sEc25 / n, 1); p.print(',');
  p.print(sEc / n, 1); p.print(',');
  p.print(sTurbVolt / n, 3); p.print(',');
  p.print(sTurbNtu / n, 1); p.print(',');
  p.println(nWindow);
}

void tulisHeaderJikaBaru() {
  if (SD.exists(FILE_NAME)) return;
  File f = SD.open(FILE_NAME, FILE_WRITE);
  if (f) {
    f.println(F("waktu,waktu_ms,lat,lon,sat,fix,suhu_c,tds_mentah,tds_ppm,ec25_us,ec_us,tds_volt,turb_v0,turb_volt,turb_ntu,nomor"));
    f.close();
  }
}

// ---------------------------------------------------------------
// Pengambilan row, rata-rata, dan pengiriman
// ---------------------------------------------------------------

void ambilRow() {
  ds18b20.requestTemperatures();
  jeda(800);  // tunggu konversi DS18B20 sambil membaca GPS
  Baris b;
  b.suhu = ds18b20.getTempCByIndex(0);
  if (b.suhu == DEVICE_DISCONNECTED_C) b.suhu = 25.0;  // fallback jika sensor lepas

  b.tdsVolt = bacaMedian(PIN_TDS) * VREF / 1024.0;
  b.tdsMentah = hitungTdsMentah(b.tdsVolt, b.suhu);
  b.tds = kalibrasiTds(b.tdsMentah);
  b.ec25 = hitungEc25(b.tds);
  b.ec = hitungEcAktual(b.ec25, b.suhu);

  b.turbVolt = bacaMedian(PIN_TURB) * VREF / 1024.0;
  b.turbNtu = hitungNtu(b.turbVolt);

  nomor++;

  // Row mentah: Serial dan SD card saja
  tulisBaris(Serial, b);
  if (sdOk) {
    File f = SD.open(FILE_NAME, FILE_WRITE);  // buka-tulis-tutup tiap baris agar data aman jika daya mati
    if (f) {
      tulisBaris(f, b);
      f.close();
    } else {
      Serial.println(F("Gagal buka file SD (kartu terlepas?). Reset Arduino setelah kartu dipasang"));
    }
  }
  // Row mentah juga dikirim lewat LoRa (awalan "R,")
      if (loraOk) {
        LoRa.beginPacket();
        LoRa.print(F("R,"));
        tulisBaris(LoRa, b);
        LoRa.endPacket();
      }
      
  // Tambahkan ke penjumlah rata-rata
  sSuhu += b.suhu;
  sTds += b.tds;
  sEc25 += b.ec25;
  sEc += b.ec;
  sTurbVolt += b.turbVolt;
  sTurbNtu += b.turbNtu;
  nRow++;
  if (lastPvtMs != 0 && (millis() - lastPvtMs < 3000) && gFixOk) {
    sLat += gLat;
    sLon += gLon;
    nFix++;
  }
}

void kirimRataRata() {
  nWindow++;
  Serial.print(F("RATA-RATA: "));
  tulisRataRata(Serial);

  // Hanya data rata-rata yang dikirim lewat LoRa
  if (loraOk) {
    LoRa.beginPacket();
    LoRa.print(F("A,"));
    tulisRataRata(LoRa);
    LoRa.endPacket();
    Serial.println(F("LoRa terkirim"));
  }

  // Mulai jendela baru
  sSuhu = sTds = sEc25 = sEc = sTurbVolt = sTurbNtu = 0;
  sLat = sLon = 0;
  nRow = nFix = 0;
  tWindow = millis();
}

// ---------------------------------------------------------------

void setup() {
  Serial.begin(9600);

  // Dua perangkat SPI (SD dan LoRa): pastikan kedua CS tidak aktif (HIGH) sebelum inisialisasi
  pinMode(PIN_SD_CS, OUTPUT);
  digitalWrite(PIN_SD_CS, HIGH);
  pinMode(PIN_LORA_CS, OUTPUT);  // D10 = SS bawaan Uno, harus OUTPUT agar SPI master berjalan
  digitalWrite(PIN_LORA_CS, HIGH);

  ds18b20.begin();
  ds18b20.setWaitForConversion(false);  // agar GPS tetap terbaca saat menunggu suhu

  // SD card
  if (SD.begin(PIN_SD_CS)) {
    sdOk = true;
    tulisHeaderJikaBaru();
    Serial.println(F("SD OK"));
  } else {
    Serial.println(F("SD GAGAL - cek wiring dan format FAT32"));
  }

  // LoRa: parameter harus sama dengan penerima
  LoRa.setPins(PIN_LORA_CS, PIN_LORA_RST, PIN_LORA_DIO0);
  if (LoRa.begin(LORA_FREQ)) {
    LoRa.setTxPower(LORA_TX_POWER);
    LoRa.setSpreadingFactor(10);
    LoRa.setSignalBandwidth(125E3);
    LoRa.setCodingRate4(5);
    LoRa.enableCrc();
    loraOk = true;
    Serial.println(F("LoRa OK"));
  } else {
    Serial.println(F("LoRa GAGAL - cek wiring (CS D10, RST D3, SPI, VIN 5V)"));
  }

  // GPS: tunggu pesan UBX pertama
  gps.begin(GPS_BAUD);
  unsigned long t = millis();
  while (millis() - t < 5000 && lastPvtMs == 0) pumpGps();
  Serial.println(lastPvtMs != 0 ? F("GPS UBX OK") : F("GPS tidak merespons - cek kabel TX GPS ke D8"));

  // Kalibrasi awal (GPS tetap dibaca selama kalibrasi)
  kalibrasiAwal();

  // Tunggu GPS dapat lokasi (fix) dan waktu valid sebelum mulai mencatat
  Serial.println(F("Menunggu GPS dapat lokasi dan waktu (kirim karakter apa saja untuk melewati)..."));
  unsigned long tLapor = 0;
  while (!gpsSiap()) {
    pumpGps();
    if (Serial.available()) {
      while (Serial.available()) Serial.read();
      Serial.println(F("Menunggu GPS dilewati"));
      break;
    }
    if (millis() - tLapor >= 2000) {
      tLapor = millis();
      Serial.print(F("Menunggu GPS: sat="));
      Serial.print(gSat);
      Serial.print(F(" fix="));
      Serial.print(gFixType);
      Serial.print(F(" waktu_valid="));
      Serial.println(gTimeOk ? F("ya") : F("belum"));
    }
  }
  Serial.println(gpsSiap() ? F("GPS siap, mulai mencatat") : F("Mulai mencatat tanpa fix GPS"));
  tWindow = millis();
}

void loop() {
  pumpGps();

  if (millis() - tTerakhir >= INTERVAL_MS) {
    tTerakhir = millis();
    ambilRow();
  }

  if (nRow > 0 && millis() - tWindow >= WINDOW_MS) {
    kirimRataRata();
  }
}