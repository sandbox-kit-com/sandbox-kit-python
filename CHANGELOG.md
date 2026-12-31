# Changelog

## Unreleased

- (EN) iot: `Device` for Python and MicroPython (ESP32)
- (JA) iot: Python と MicroPython（ESP32）の `Device`
- (EN) iot: `App` reads, gives instructions and follows changes
- (JA) iot: 読む、指示する、変化を受け取る `App`
- (EN) iot: `App.wait_state()` and `App.wait_record()`, for tests of real devices; example `examples/device_test`
- (JA) iot: 実機のテストに使う `App.wait_state()` と `App.wait_record()`、見本 `examples/device_test`
- (EN) iot: `iot_ota` replaces a program over the network, checks it first, and goes back when it does not work; example `examples/ota`
- (JA) iot: プログラムを遠くから入れ替える `iot_ota`（入れる前の確かめ、動かないときの巻き戻し）、見本 `examples/ota`
- (EN) iot: `iot_files.Files` puts, reads, lists and deletes what is larger than a value
- (JA) iot: 大きなものを扱う `iot_files.Files`（波形や画像を置く、読む、並べる、消す）
- (EN) iot: `iot_key.Key` signs hello with a key of the device, instead of showing a device token
- (JA) iot: デバイストークンの代わりに、デバイスの鍵で名乗りに署名する `iot_key.Key`
- (EN) iot: `iot_certificate.CertifiedKey` shows a certificate of the key, gets it and renews it
- (JA) iot: 鍵の証明書をもらい、それで名乗り、期限の前に取り直す `iot_certificate.CertifiedKey`
- (EN) iot: `iot_gateway.Gateway` carries others that cannot reach the server themselves (BLE, LoRa)
- (JA) iot: 自分ではつながらないもの（BLE、LoRa）の代わりに送り、受け取る `iot_gateway.Gateway`
