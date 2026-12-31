# sandbox-kit（Python・MicroPython）

[English](README.md)

[Sandbox Kit](https://sandbox-kit.com/)（クラウドのサービスを、無料・登録なしで試して学ぶ場所）のクライアントライブラリです。Python（3.9 以上）で動き、同じコードが MicroPython でも動きます。ほかのパッケージには頼りません。

今入っているのは、[IoT Sandbox Kit](https://iot.sandbox-kit.com/) のデバイス **`sandbox_kit.iot`** と、デバイスを使う側のプログラム **`sandbox_kit.iot_app`** です。デバイスは、JavaScript・Arduino のライブラリと同じ決まりで動き、どれも同じテストを通ります。

> 0.x のあいだは、名前が変わることがあります。Sandbox Kit は、保存も稼働も約束しません。仕事には使わないでください。
>
> 送るのは、人に見られても大丈夫なデータだけにします。本物の名前・住所・連絡先や、自分で撮った写真（撮った場所が入っていることがあります）は使わず、作り物で試します。くわしくは[入れてよいもの、だめなもの](https://sandbox-kit.com/guide/#data)にあります。

## 試す

1. [iot.sandbox-kit.com](https://iot.sandbox-kit.com/) でワークスペースを作り、チャネル `room` を作成する。
2. `pip install sandbox-kit`
3. ワークスペースの ID を入れて、動かす:

```python
import random, time
from sandbox_kit.iot import Device

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-first-lamp", store="token.txt")

@device.on_desired                      # 画面で決めた、あるべき状態
def desired(state):
    print("LED", state.get("led"))
    device.report({"led": state.get("led")})   # そうなったことを知らせる

@device.on_command("beep")              # 返した値が、コマンドの結果になる
def beep(args):
    return {"beeped": True}

device.on_error(print)
device.start()
last = 0
while True:
    device.loop()                       # 何度も呼ぶ。待ち受けの間も、すぐに戻る
    if time.time() - last >= 10:
        last = time.time()
        device.send("room", {"temperature": 20 + random.random() * 5})
    time.sleep(0.01)
```

## デバイスを使う側

`App` は、読む、指示する、変化を受け取る、をします。多くは API キーが要ります（管理画面の「アクセス」）。リポジトリに入れるファイルに、キーを書かないでください。

```python
from sandbox_kit.iot_app import App

app = App("https://iot.sandbox-kit.com/v1/w/<ID>", key="<API key>")
print(app.latest("room"))
app.set_desired("my-lamp", {"led": "on"})
print(app.command("my-lamp", "beep").finished().result)   # デバイスの結果を待つ

@app.on_record("room")                                    # 今の値と、届くたびに
def room(record):
    print(record["values"])

app.run_forever()
```

読むことと指示することは、応答が来てから戻ります。自分のループがあるときは、`run_forever()` の代わりに `app.loop()` を何度も呼びます。見本は `examples/` にあります。

ボードの上の `App` は、接続を1本だけ使います（`https://` では、2本分のメモリがないため）。あなたの要求のたびに待ち受けを切り上げ、そのあと続きから待ちます。`https://` では、つなぎ直しに約3秒かかり、その間はループが止まります。

## プログラムを遠くから入れ替える（OTA）

1つのファイルでできたプログラムを、管理画面の「配布」から入れ替えます。PC でも、MicroPython のボードでも同じです。

```python
# main.py: デバイスに置いたまま、変えない
from sandbox_kit import iot_ota
iot_ota.run("app")                  # app.py か、届いた新しいほうを動かす
```

```python
# app.py: これを配る
from sandbox_kit.iot import Device
from sandbox_kit.iot_ota import Ota

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-lamp", firmware_version="1.0.0")
ota = Ota(device, "<「配布」の画面の公開鍵>")
device.run_forever()
```

署名を確かめてからダウンロードし、今のファイルの隣に書いて、仮に動かします。サーバーに届いたら本採用にして `done` を報告します。エラーで止まった、終わってしまった、3分以内にサーバーに届かなかった、のどれかなら、前のものに戻り、理由を付けて `failed` を報告します。同じ配布は、もう入れません。

- 版は毎回上げます。プログラムの中の `firmware_version` と、画面で登録する版を同じにします。
- 配るファイルに、パスワードを書かないでください。ボードの Wi-Fi の接続は `main.py` で行います。
- `on_start(version)` で `False` を返すと、今は入れません（電池が少ない、使っている最中、など）。次の同期でまた聞きます。
- 眠るデバイスは、`ota.busy` が `False` になるまで `loop()` を続けてから眠ります。
- 入れ替わるのは `app.py` だけです。MicroPython そのもの、ライブラリ、`main.py` は変わりません。

見本は `examples/ota/`、考え方はガイド「[OTA](https://iot.sandbox-kit.com/docs/ota.html)」にあります。

## ファイル

細かく測った波形や、画面に出す画像のような、値より大きなものです。使うときだけ `iot_files` を読み込みます。

```python
from sandbox_kit.iot_files import Files

files = Files(device)                          # デバイスの一時トークンで。API キーは要らない
files.put("pump1/latest.csv", data)             # bytes か str。同じ名前なら新しい版になる
menu = files.get("signage/menu.png")           # bytes
```

`Files(app)` なら、`App` の API キーで読み書きします。応答が来るまで戻らず、その間 `loop()` は進みません。全部を置くメモリのないボードでは、`"rb"` で開いたファイルを `put` に渡し、`files.get(name, write=f.write)` で受け取ると、少しずつ読み書きします。PSRAM のない ESP32 で `https://` を使うなら、この形にします（30 KB をメモリに置くと、つなげませんでした）。1つ 256 KB まで、全部で 20 MB・500個までです。考え方は、ガイド「[大きなデータを送る、画面に画像を出す](https://iot.sandbox-kit.com/docs/files.html)」にあります。

## ゲートウェイ

BLE や LoRa のセンサーのように、自分ではサーバーにつながらないものの代わりに送り、受け取ります。使うときだけ `iot_gateway` を読み込みます。

```python
from sandbox_kit.iot_gateway import Gateway

gateway = Gateway(device)

def heard(address, celsius):                   # 無線を受けるあなたのコードから呼ぶ
    gateway.child(address, hardware="ble-thermo").send("cold", {"temperature": celsius})
```

子は、サーバーでは1台ずつのデバイスになります。`child()` は、同じ ID ならいつも同じものを返し、`Device` と同じ `send` `report` `event` `log` `on_desired` `on_config` `on_command` を持ちます。値には、聞こえた時刻が付きます。子に値がなくても聞こえたときは、`heard()` を呼びます。1分聞こえない子は、送る中身に入れません。だから、止まった子はサーバーでもオフラインになります。先に、管理画面でゲートウェイのプロファイルの通信の型を「ゲートウェイ」にします。考え方は、ガイド「[ゲートウェイ](https://iot.sandbox-kit.com/docs/gateway.html)」にあります。

## トークンの代わりに鍵で名乗る

ふだんはデバイストークンで足ります。鍵を使うと、秘密を一度も送りません。デバイスが名乗りに署名し、サーバーは公開鍵だけを持ちます。使うときだけ `iot_key` を読み込みます。

```python
from sandbox_kit.iot import Device
from sandbox_kit.iot_key import Key

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-lamp", key=Key("lamp.pem"))
```

秘密鍵は、最初の名乗りのときに作り、そのファイルに置きます（PEM、P-256。ほかで作った鍵も使えます）。最初の名乗りで、公開鍵をサーバーに知らせます。管理画面で認証を付ける（または `provisioning_token` を渡す）と、そのあとは、この鍵を持つものだけがそのデバイスとして名乗れます。ファイルをなくしたら、画面の「受け渡しをやり直す」で戻します。リポジトリに入れないでください。ボードの中のファイルは、ボードを手にした人には読めます。PSRAM のない ESP32 では、署名に約0.7秒かかり、その間は `loop()` が止まります（名乗るときだけ。起動して最初は約2秒）。

`CertifiedKey` を使うと、同じ鍵の証明書で名乗ります。証明書は、鍵がだれのものかを認証局が保証したもので、期限があります。デバイスは、認証できたあとに、ワークスペースの認証局へ頼んで証明書をもらい（1年有効）、2つめのファイルに置き、期限の3分の2が過ぎたら次をもらいます。期限が切れたり失効したりしたら、登録済みの鍵で名乗って、もらい直します。デバイスを締め出すときは、鍵も失効させます。

```python
from sandbox_kit.iot_certificate import CertifiedKey

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-lamp", key=CertifiedKey("lamp.pem", "lamp.crt"))
```

## 実機をテストする

`App` は、テストの手と目になります。頼んで、デバイスが「そうなった」と言うまで待ちます。

```python
def test_led_turns_on():
    app.set_desired("my-lamp", {"led": "on"})
    app.wait_state("my-lamp", {"led": "on"})     # 70秒以内にそうならなければ、Error になる
```

`examples/device_test/` は、仮想デバイスにも、ほかのデバイスにも使えます。ESP32 への書き込みから行う一式は、Arduino のライブラリの `examples/DeviceTest` にあります。考え方は、ガイド「[実機を自動でテストする](https://iot.sandbox-kit.com/docs/test.html)」にあります。

## ライブラリが受け持つこと

名乗り（hello）と、一時トークンが切れたときの名乗り直し。サーバーが決めた間隔に従うこと。ループを止めない待ち受け。応答が届かなかったときの送り直し（レコードは二重にならず、コマンドは2回実行しない）。サーバーの時計に直した計測時刻。デバイストークンの保存。

つなぐあいだだけは止まります（ボードの `https://` では長くなります）。

## ボード

ボードごとの違いは、あなたのプログラムではなく `platform.py` が受け持ちます。MicroPython では、端末の ID と機種は書かなくてもわかり、デバイストークンは ESP32 では NVS、ほかではファイルに残します。ライブラリは GitHub から入れます。

```
mpremote mip install github:sandbox-kit-com/sandbox-kit-python/mpy     # MicroPython 1.29 用に翻訳済み。PSRAM のないボードで https:// を使うとき
mpremote mip install github:sandbox-kit-com/sandbox-kit-python         # ソースのまま。どの版でも使える
```

翻訳済みかどうかで違いが出ます。PSRAM のない ESP32 でソースのまま読み込むと、MicroPython が TLS に要るメモリまで使ってしまい、`https://` が `ENOMEM` で失敗します。

ボードで `https://` を使うときは、`ca=`（サーバーの CA 証明書。管理画面にあります）か `verify=False` を渡します。秘密でない値なら、軽い `http://` で十分です。証明書を確かめるのに要るボードの時計は、先にサーバーの時刻で合わせます。ESP32 と MicroPython 1.29 で確かめました。

## おもな名前

`Device(url, hardware_id, hardware, firmware_version, info, device_token, provisioning_token, store, wait, batch_ms, max_records, ca, verify, key)` · `start` `loop` `stop` `run_forever` `flush` · `send` `report` `event` `log` `info` `result` `firmware_status` `active` · `on_desired` `on_config` `on_command` `on_firmware` `on_hello` `on_device_token` `on_error` `on_dropped`

`Ota(device, public_key, on_start, on_progress, on_restart)` · `on_trial` `busy` · `iot_ota.run(name, folder, trial_ms)`

`App(url, key, ca, verify, timeout_ms, one_connection)` · `latest` `records` `all_records` `rollups` `state` `variable` · `send` `set_desired` `set_variable` `command` `command_all` `get_command` · `on_record` `on_state` `on_variable` `on_error` `forget` · `wait_state` `wait_record` · `loop` `run_forever` `close`

`Gateway(device, max_records)` · `child(hardware_id, hardware)` `forget` `children`

`Key(path)` · `public_key` `fingerprint` `sign`

`CertifiedKey(path, certificate)` · `expires` と、`Key` のすべて

`Files(device か app)` · `put(name, data, type, meta)` `get(name, version, write)` `info` `list(prefix, limit, cursor)` `delete`

## テスト

`uv run pytest`。`tests/scenarios/iot.json` に、デバイスがすることを順に書いてあります。Sandbox Kit のどのクライアントライブラリも、同じファイルで確かめます。原本はサーバーのリポジトリにあるので、変えたいときは issue で知らせてください。

MIT License
