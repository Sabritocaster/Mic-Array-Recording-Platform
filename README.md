# Vehicle Sound Recorder

DIY dizi (ESP32 + 4×INMP441) ve ReSpeaker v3.1 ile araç sesi kaydı. İki dizi tek tek veya aynı anda kullanılabilir. Program arayüzü İngilizcedir.

## Kurulum (kayıttan önce, internet varken)

1. Mac'te Python 3.11–3.14 yoksa [python.org](https://www.python.org/downloads/macos/) üzerinden kurun.
2. Bu klasörü Mac'e kopyalayın.
3. Terminal'i açın, `bash ` yazın (sonda boşluk), `start.command` dosyasını pencereye sürükleyin ve Enter'a basın. İlk açılış paketleri indirir; sonrakiler internet istemez.
4. macOS mikrofon izni sorarsa **Allow** deyin. Sormadıysa ve ReSpeaker "Only silence arrives" gösteriyorsa: System Settings > Privacy & Security > Microphone > Terminal'i açın ve programı yeniden başlatın.

Donanımsız denemek için aynı komutun sonuna ` --simulate` ekleyin.

## Her seferinde açma

1. Dizileri USB ile Mac'e takın.
2. `start.command` dosyasına çift tıklayın. macOS engellerse System Settings > Privacy & Security altında bir kez **Open Anyway** deyin ya da 3. adımdaki `bash` yöntemini kullanın.
3. Açılan Terminal penceresini kapatmayın; kapanırsa program da kapanır.

## Sahaya çıkmadan kontrol

- [ ] İki dizi de **Connected** yazıyor, dört mikrofonun çubuğu da oynuyor.
- [ ] ReSpeaker "has only 1 input channel(s)" demiyor. Diyorsa kartta 1 kanallı firmware var; ham kayıt için `6_channels_firmware.bin` gerekir. Seeed bunun Linux'tan yüklenmesini öneriyor ([talimat](https://wiki.seeedstudio.com/ReSpeaker_Mic_Array_v2.0/)).
- [ ] Telefonda beyaz gürültü çalıp 0° ve 90° yönüne koyunca iki dizi de doğru yönü gösteriyor. Sabit bir kayma varsa **Settings > Use current direction** ile düzeltin. Açı ters yönde artıyorsa kanal sırası yanlıştır; **Settings** içinden M1–M4 kanallarını değiştirin.
- [ ] Kısa bir **Free / pilot test** kaydı alınıp dinlendi.

ReSpeaker'da 0° yönü 4. ham mikrofonun tarafıdır. Bu bilgi v2.0 kartı için yazılmış ODAS ayar dosyasından alındı, v3.1 üzerinde ölçülmedi. Doğru yönü telefonla bulup kartın üstünde işaretleyin.

## Kayıt

1. **Choose folder…** ile ana klasörü seçin, **New session…** ile oturum açın (yer, hava, zemin, araç bilgileri).
2. Soldan senaryoyu seçin ya da **Plan** sekmesinde bir satıra çift tıklayın. Kayıttan sonra program sıradaki eksik maddeye geçer.
3. **Record** (⌘R). İki dizi birlikteyken önce 5 saniyelik alkış süresi gelir, sonra ölçüm, sonra yine alkış. Alkışı iki diziye eşit uzaklıkta ve kameranın gördüğü yerde yapın.
4. Dairesel ve düz geçişlerde araç zemin işaretinden geçerken **Mark** (⌘K), bitince **Finish** (⌘E).
5. **Check** sütununa bakın. "OK" değilse dinleyin, gerekirse **Record again…** deyin.

Silme ve yeniden kayıt onay ister. Dosyalar Çöp Sepeti'ne gider. Yeniden kayıtta eski kayıt, yenisi kaydedildikten sonra taşınır.

Yerleşim: 8 açı, daire ve iki araç senaryolarında dizileri yan yana koyun. Düz geçiş ve mesafe testinde aralarında 5 m bırakın, 0° işaretleri aynı yöne baksın.

## Plan (2 araba + 1 motosiklet)

Ortam sesi dışında her kayıt 3 kez alınır. Aynı düzenin üç tekrarı art arda gelir. Arabalarda rölanti, 2000 ve 3000 rpm ayrı kayıtlardır. Motosiklette devir okunamadığı için planda yalnızca rölanti vardır; gaz verilmiş kayıt için elle **Revved, rpm unknown** seçilebilir.

| Senaryo | Kayıt |
|---|---|
| Static, arabalar: 2 × 8 açı × 2 mesafe (5, 10 m) × 3 devir × 3 tekrar | 288 |
| Static, motosiklet: 8 açı × 2 mesafe × 3 tekrar | 48 |
| Two-array distance, arabalar: 2 × 3 mesafe (5, 10, 20 m) × 3 devir × 3 tekrar | 54 |
| Two-array distance, motosiklet: 3 mesafe × 3 tekrar | 9 |
| Circle: 3 araç × 2 yön × 3 tekrar (kayıt başına 3 tur) | 18 |
| Pass-by: 3 araç × 2 hız × 2 yön × 3 tekrar | 36 |
| Two vehicles: 3 çift × 3 açı farkı × 3 tekrar (rölanti) | 27 |
| Ambient: başta ve sonda 60 sn | 2 |
| **Toplam** | **482** |

## Dosyalar

```
<ana klasör>/<tarih>_<oturum>/
  session.json, recordings.csv
  <saat>_static_car1_5m_az045_2000rpm_r1/
    take.json                    koşullar, işaretler, alkış, sorunlar
    ..._diy_4ch.wav + .json      4 ham kanal tek dosyada (yön analizi için bunu kullanın)
    ..._diy_M1.wav … M4.wav      her mikrofon ayrı
    ..._diy_mix.wav              4 mikrofonun ortalaması, tek kanal (dinlemek için)
    ..._respeaker_...            aynı dosyalar
```

İki dizi de 10 kHz kaydeder. ReSpeaker 16 kHz çalışır; program dört kanalı aynı filtreyle 10 kHz'e indirir (`config.yaml` içinde `record_rate`). Alkış ve ölçüm bölümlerinin örnek numaraları JSON'daki `phases` alanındadır. Kaybolan paketler sıfırla doldurulur ve `gaps` alanına yazılır. `4ch` dosyaları `Drone/host/tools/` altındaki araçlarla açılır; `offline_doa.py` DIY geometrisini kullandığı için ReSpeaker dosyalarında yanlış açı verir.

## Ayarlar ve kod

Mikrofon konumları, frekans bandı ve alkış süresi `config.yaml` içindedir. DIY dizi yeniden kalibre edilirse `Drone/host/config.yaml` içindeki `mics` ve `channel_delay_samples` değerlerini buraya kopyalayın. `recorder_app/receiver.py` ve `doa.py`, Drone projesindeki dosyaların değiştirilmemiş kopyalarıdır.
