# `zmgj_v1.1.1_12222107.apk` 逆向工程报告
### —— 加拿大28 开奖号码的解析链路与下一期统计推演

> 分析时间：2026-12-28（Asia/Shanghai）  
> 样本：`C:\Users\1127\Downloads\zmgj_v1.1.1_12222107.apk`  
> 产物：`JND28_Live.exe`（单文件可执行程序）、`src/jnd28_live.py`（源码）、`evidence/`（原始回显）

---

## 1. 一句话结论

1. APK 的真实业务是原生 Kotlin/Java（`classes4.dex` 等 10 个 dex），没有整体加壳；`assets/` 里的两个 uni-app 工程（`HelloUniV3Test`、`unimp`）只是 DCloud 示例壳，不是业务逻辑。
2. APK 启动时从 CDN 拉取 **AES-CBC 加密的 `app_config.txt`**，解密后得到 5 条 API 线路；接口基址为 `https://<line>/api/v1/`。
3. 请求签名头是 **AES-ECB + 时间戳/随机数 + 小时密钥表**；用这套算法可以正常拿到游客 token，并访问游戏目录等公开接口。
4. 目标玩法是 **“加拿大28”**：`gameId=139`、`lotteryId=32`，共 6 个赔率房间（1.8 / 1.88 / 2.0 / 2.0-4.2-5.0 / 2.8 / 3.2）。APK 只展示接口返回的 `code[3] + sum`，**本身不计算开奖号码**。
5. 所有 `/api/v1/lottery/*` 开奖接口对游客 token 返回 `code=401 登录已经过期，请重新登录!`；要拉取该 App 自己的开奖数据需要真实登录态。本次没有注册账号、没有投注、没有进行任何资金相关操作。
6. “加拿大28”公开口径来自 **BCLC Keno**：每期 20 个号码，取固定 6 个位置之和的个位组成 3 个数字，和值为 0–27。用公开镜像的 5000 期原始 20 码复算，与官方派生结果 **5000/5000 完全一致**，期号连续，间隔 210 秒（维护窗口 2190 秒）。
7. 交付的 `JND28_Live.exe` 走的就是这条数据链路：实时读取原始 20 码 → 本地复算 → 与派生结果交叉校验 → 每 3.5 分钟自动更新 → 输出下期“统计推演”。**它不是预言机**：2000 期滚动回测显示三码命中率 0.05%（随机 0.10%）、和值首选 7.85%（理论上限 7.50%）、大小 51.6%（随机 50%），没有任何可利用的预测优势。

---

## 2. 样本与工具

| 项 | 值 |
|---|---|
| 文件名 | `zmgj_v1.1.1_12222107.apk` |
| 大小 | 116,768,221 bytes |
| SHA-256 | `04E7845CE7A222070B443781E31BF6B5819896DAE00294154A5A22CBDB72DF2B` |
| 包名 | `com.sxhdghe.dxhgdlg` |
| versionName / versionCode | `1.1.1` / `111` |
| compileSdkVersion | 34 |
| 入口 Activity | `com.example.sports.activity.SplashActivity`（启动后进入 `com.example.sports.MainActivity`） |
| ZIP 条目数 | 6778 |
| dex 数量 | 10（`classes.dex` ~ `classes10.dex`；除 `classes2.dex` 仅 964 字节、`classes10.dex` 约 0.99 MB 外，其余 8 个为 6.5–9.7 MB） |
| 主要三方库 | OkHttp3 / Retrofit2 / RxJava2 / Gson、NetEase NIM、DCloud uni-app、Firebase Analytics、Glide、MMKV、Breakpad、Weex/IJKPlayer、EventBus、XPopup |

使用的分析工具：

| 工具 | 用途 |
|---|---|
| `androguard 4.1.4` | 解析 Manifest、AXML、资源表 |
| `jadx 1.5.7`（Temurin JRE 17） | 反编译 `classes4.dex` → 2676 个 Java 文件（6 个方法反编译报错，其余正常） |
| Python 3.12 + `pycryptodome` | 解密远程配置、复现签名头、调用接口 |
| `curl` / PowerShell | 数据源与接口连通性验证 |
| `PyInstaller 6.22.3` | 打包 `JND28_Live.exe` |

> 说明：本机无 Java 环境，分析时临时下载了 jadx 与 Temurin JRE 到 `zmgj_work/tools/`；所有反编译产物在 `zmgj_work/jadx4/`，原始解包在 `zmgj_work/apk/`，脚本在 `zmgj_work/scripts/`。

---

## 3. APK 结构判断

```
zmgj_v1.1.1_12222107.apk
├─ AndroidManifest.xml              # package=com.sxhdghe.dxhgdlg, versionCode=111
├─ resources.arsc / res/            # 图片与常规资源（混淆后的文件名）
├─ classes.dex … classes10.dex      # 业务 + 三方 SDK
├─ lib/{arm64-v8a,armeabi-v7a,x86_64}/
│   ├─ libweexjss.so / libweexcore.so / libijkffmpeg.so ...
│   ├─ libhigh_available_android.so, libmmkv.so, libbreakpad-core.so
├─ assets/
│   ├─ apps/__UNI__F743940/www/     # uni-app 示例 HelloUniV3Test（793KB app-service.js）
│   ├─ apps/__UNI__B61D13B/www/     # uni-app 示例 unimp
│   ├─ MessageConfig                # 24 个彩种 codeName ↔ 中文名（UTF-8，个别控制符）
│   ├─ MessageCPInfo/*.json         # 各彩种玩法/赔率（含 jldbs = 加拿大卑诗）
│   ├─ win_lottery.zip / win_lottery2.zip, *.svga  # 动画资源
│   └─ uni-jsframework*.js
└─ META-INF/                        # 签名文件
```

关键类（均在 `classes4.dex` 反编译结果中）：

| 类 | 作用 |
|---|---|
| `com.example.sports.AppConfig` | 硬编码 CDN 配置地址、线路域名、salt、小时密钥表、merId |
| `com.example.sports.activity.SplashVm` | 拉取/解密 `app_config.txt`，选择线路并设置 API 基址 |
| `com.example.common.util.AESCrypt` | 配置解密（AES/CBC/PKCS7，零 IV，密钥 = SHA-256(密码)） |
| `com.example.common.util.AesEcbUtil` | token 头加密（AES/ECB/PKCS7）与密钥派生 |
| `com.example.common.net.InterceptorUtil` | 组装所有请求头 |
| `com.example.common.net.RetrofitServiceManager` | OkHttp + Retrofit 初始化，`baseUrl = 线路 + /api/v1/` |
| `com.example.game28.net.Game28Server` | 28 类玩法接口（开奖、下注、余额…） |
| `com.example.game28.LotteryGame28Activity` | 28 玩法界面：倒计时、开奖展示、下注 |

---

## 4. 远程配置解密链路

### 4.1 硬编码的配置地址

`AppConfig.java`（`ZMConfig` 静态内部类，行 162–213）中写死：

- `hostList`（7 个，路径均为 `/public/site_1056_oss/static/config/app_config.txt`）：  
  `wsa5rk.topzjf.com`、`wsa5rk.llgkbcr.com`、`wsa5rk.dzxdaiy.com`、`wsa5rk.qjklasgy.com`、`wsa5rk.haltpai.com`、`wsa5rk.yckt001.com`、`wsa5rk.dphnnp.com`
- `officialList`（8 个官网）：`zmgj01.com` … `zmgj08.com`
- `salt = "L9PuxP_YIJbAk"`，`offset = 4`，`merId = "1056"`
- `keyList`：30 个 13 字符的混淆密钥（`AadDxRcC6ulQA`、`W2tdw*LwplzEP` … `UtQKhAFny^8w*`）

### 4.2 配置拉取与解密

`SplashVm.getLineAllConfig()`（行 735–776）：

1. `GET <host>/public/site_1056_oss/static/config/app_config.txt?v=<随机数>`，响应是 JSONP：`getJSONP._JSONP({"config":"<Base64>"})`
2. 取括号内 JSON 的 `config` 字段，调用 `AESCrypt.decrypt("57feaa48112bc0e7", config)`；
3. `AESCrypt` 实现：`key = SHA-256(password)`（32 字节 = AES-256），`AES/CBC/PKCS7Padding`，16 字节全 0 IV，Base64 `NO_WRAP`；
4. 解密得到 `AllConfigBean` JSON，其中 `root.result.line` 为逗号分隔的 API 线路。

等价 Python：

```python
import base64, hashlib, json, re, urllib.request
from Crypto.Cipher import AES

raw = urllib.request.urlopen("https://wsa5rk.topzjf.com/public/site_1056_oss/static/config/app_config.txt").read().decode()
b64 = json.loads(re.search(r"\((.*)\)\s*$", raw, re.S).group(1))["config"]
key = hashlib.sha256(b"57feaa48112bc0e7").digest()
plain = AES.new(key, AES.MODE_CBC, iv=b"\x00" * 16).decrypt(base64.b64decode(b64))
plain = plain[:-plain[-1]]                       # 去 PKCS7 padding
cfg = json.loads(plain.decode("utf-8"))
print(cfg["root"]["result"]["line"].split(","))
```

### 4.3 实测解密结果（2026-12-28 04:49 北京时间）

```
line = https://wsa5xl1.csxwsp.com,https://wsa5xl1.jumfla.com,https://wsa5xl1.jzzmsm.com,
       https://inozpa5.pcmtqf.com,https://indbca5.sdhaoka.com
lost_contact = https://zmgj01.com,...,https://zmgj05.com
andriod.version = 111, up_url = .../zmgj_v1.1.1_12222107.apk   # 与在分析样本同版本
ios.status = 1, andriod.status = 1
yun_xin_key = 3j09F1iS3s3s0i5XTr63naYNBipTgVSsiULVntzuO2UJpeHLXhxNTdE+ZlC6l5AX
```

解密后的完整 JSON 见 `evidence/app_config.decrypted.json`。

`SplashVm.setLineConfig()`（行 723–731）确定最终基址：

```
Constants.APP_DEFAULT_DOMAIN = line + "/api/v1/"
```

---

## 5. API 协议、请求头与签名

### 5.1 请求头（`InterceptorUtil.getHeaders`，行 51–63）

| Header | 值 | 说明 |
|---|---|---|
| `versionCode` | `111` | AppUtils.getAppVersionCode |
| `version` / `app_version` | `1.1.1` | versionName |
| `app_build` | `111` | versionCode + flavor |
| `device` | `android` | 固定 |
| `timestamp` | `<13 位毫秒时间戳><3 位随机数>` | 例如 `1798405072500787`；随机数 100–998 |
| `merid` | `1056` | Constants.MER_ID |
| `identifier` | `com.sxhdghe.dxhgdlg` | 包名 |
| `customerUID` | 会员 ID；游客为空串 | AccountManageUtils.getMemberId() |
| `token` | AES-ECB(Base64(…)）加密后的 token | 见 5.2 |
| `mobileModel` | `Build.BRAND + " " + Build.MODEL`（若 MODEL 已含 BRAND 则只取 MODEL） | 随意真实值即可 |
| `deviceVersion` | `Android <Build.VERSION.RELEASE>` | 如 `Android 14` |
| `line` | `line1` … `line5` | 当前线路序号 |
| `Site-Code` / `Authorization` | 空串 | 活动相关，普通接口为空 |
| `User-Agent` | `okhttp/3.14.9` | OkHttp 默认 |

### 5.2 token 头的生成（`AppExtKt.getRandom` + `AppConfig.ZMConfig.getAppKey` + `AesEcbUtil`）

```text
random     = Random().nextInt(899) + 100           # 100..998
ts         = str(System.currentTimeMillis())       # 13 位
hour       = 设备本地时钟的小时 (0..23)
appKey     = f"{random}{salt}!{keyList[hour + offset]}-{ts}{random}{offset}"
             # salt="L9PuxP_YIJbAk", offset=4
encKey     = md5_hex(appKey)[offset : offset + 16]  # 16 个 ASCII 字符 → 16 字节 AES-128 key
tokenHeader= Base64( AES-ECB-PKCS7( encKey, token_plain ) )
timestamp头 = ts + str(random)
```

- 游客状态下 `token_plain` 为空串（`BuildConfig.FLAVOR`=""），加密结果是一个 PKCS7 填充块的 Base64，16 字节。
- 执行 `GET /api/v1/token` 后返回 `data.token`（32 位 hex），保存后下一次请求把它作为 `token_plain` 加密放进 `token` 头。
- 服务端用 `timestamp` 头最后 3 位还原 `random`、前 13 位还原 `ts`，再按小时密钥表推导 `encKey` 解密验证。

> 实测：随机数用 8 位时返回 `{"code":403,"msg":"非法请求！"}`；改成源码中的 3 位（100–998）立即成功 → 反向验证了该签名算法。

### 5.3 实测接口结果

| 请求 | 结果 |
|---|---|
| `GET /api/v1/token` | `{"code":200,"data":{"token":"<32hex>","registable":1,"isCaptcha":"1",…}}` |
| `GET /api/v1/game/dropDown` | 200，含“28→加拿大28”等树形目录 |
| `GET /api/v1/game/list?type=0`（或 `/game/list/type/0`、`?type=2`） | 200，7 个分组，含彩票/电子/体育/电竞/真人 |
| `GET /api/v1/lottery/play/collection` | 200，通用玩法说明（复式/单式/组选…） |
| `GET /api/v1/game/maintenanceInfo?gameId=139&gameRoomId=51027595972` | 200，`status:0`（未维护） |
| `GET /api/v1/lottery/sale/issue?gameId=139&gameRoomId=…&count=10&isFirst=1` | **401** `登录已经过期，请重新登录!` |
| `GET /api/v1/lottery/history/draw?…` | **401** 同上 |
| `GET /api/v1/lottery/index?…` | **401** 同上 |
| `GET /api/v1/lottery/getNumberSource?issue=…` | **401** 同上 |
| `GET /api/v1/lottery/trend?…` / `/road/map` / `/bt28Check` | **401** 同上 |

`lottery/list` 等需要**已登录会员**的 token；游客 token 仅能访问目录类接口。原始回显见 `evidence/live_probe.txt`。  
APK 中用于登录的是 `POST /api/v1/member/login`（字段见 `ApiServer.login`），注册有图形验证码（`isCaptcha=1`），本次未尝试。

---

## 6. “加拿大”相关玩法定位

### 6.1 加拿大28（主玩法，gameId=139）

`/api/v1/game/list?type=0` 实测：

```
gameId=139  title=加拿大28  lotteryId=32  type=1  status_name=销售中
gameRoomId=16  name=加拿大28-1.8          roomId=51027595972
gameRoomId=17  name=加拿大28-1.88         roomId=51027628241
gameRoomId=19  name=加拿大28-2.0          roomId=51027579125
gameRoomId=41  name=加拿大28-2.0/4.2/5.0  roomId=51027514008
gameRoomId=18  name=加拿大28-2.8          roomId=51027595954
gameRoomId=20  name=加拿大28-3.2          roomId=51027628110
```

（括号中的 1.8/1.88/… 是房间的赔率/返点档位名称，开奖号码所有房间共享。）

### 6.2 加拿大卑诗（另一彩种，jldbs）

`assets/MessageConfig` 解码后第 12 项：`codeName=jldbs`，`name=加拿大卑诗`。  
`assets/MessageCPInfo/jldbs.json` 是它的玩法赔率：`playid 2811–2815`（任选一中一 … 任选五中五）、`2821` 五行、`2822` 上下盘、`2823` 奇偶盘、`2824` 和值大小单双——这是 Keno 原生玩法，和“加拿大28”是两个不同彩种，不参与本程序的 28 推演。  
（题外话：该文件赔付 任选一中一 3.03、二中二 9.46、三中三 18.64、四中四 46.84…… 与官方 Keno 的固定赔率结构不同，属于平台自制盘口。）

### 6.3 开奖数据在 App 中的结构

`Game28Server.java`（行 87–88、127–128、136–140、163–164、183–184）：

```java
@GET("lottery/sale/issue")
Observable<BaseResult<LotteryDetailInfo2>> lotteryDetail(
    @Query("gameId") String gameId, @Query("gameRoomId") String gameRoomId,
    @Query("count") String count, @Query("isFirst") int isFirst);

@GET("lottery/history/draw")  // 当前期 / 历史开奖
Observable<BaseResult<HistoryTrendBean>> currentOpen(
    @Query("gameId") String str, @Query("count") String str2,
    @Query("pageSize") int i, @Query("pageNum") int i2);

@GET("lottery/trend")          // 走势
@GET("lottery/road/map")       // 路图
@GET("lottery/getNumberSource")// 指定期号的校验 Hash（IssueCheckBean.hash）
```

`LotteryDetailInfo2` 字段：`currentIssue{issue, stopTime}`、`historyIssue[{issue, code:List<String>(3 位), sum, openTime, bigSmallSingleEven, bigSmall, bigSmallEven, bigSmallSingle, singleEven, greatSmall, dragonTigerLeopard, info, sZiLeopard, …}]`。

`LotteryGame28Activity` 的消费方式：

- `getLotteryDetail(this.gameId, this.gameRoomId, str, i)`（行 1287–1378）成功后取 `lotteryDetailInfo2.getCurrentIssue().getStopTime()` 作为下注倒计时（行 1368 `mycountDownTimer`，`CountDownTimer(j*1000, 1000L)`）；
- `getHistoryIssue()`（行 1466–1488）取 `historyIssue.get(0)`，按 `code.get(0)/(1)/(2)` 显示三个号码，`getSum()` 显示和值，`getBigSmallSingleEven()` 显示“大小单双”文字；
- `lottery/getNumberSource?issue=` 返回 `hash` 字符串（`IssueCheckBean.hash` 以逗号分隔 3 段），仅用于“号码来源校验”弹窗，不是开奖号码本身。

**因此：APK 不生成号码，也不包含任何可离线推算下一期的逻辑**；号码完全来自服务端 `code/sum` 字段。

---

## 7. 开奖号码的真实来源：BCLC Keno → 加拿大28

### 7.1 算法

加拿大28（PC28）是 BCLC（不列颠哥伦比亚省彩票公司）Keno 的衍生盘口。每期 Keno 从 1–80 开出 20 个不重复号码，升序排列，位置从 1 开始：

```text
num1 = (第 2 + 第 5 + 第 8 + 第 11 + 第 14 + 第 17 位之和) % 10
num2 = (第 3 + 第 6 + 第 9 + 第 12 + 第 15 + 第 18 位之和) % 10
num3 = (第 4 + 第 7 + 第 10 + 第 13 + 第 16 + 第 19 位之和) % 10
sum  = num1 + num2 + num3        # 0..27
```

第 1 位（最小）与第 20 位（最大）不参与。大 = sum ≥ 14（否则小）；单 = sum 为奇数（否则双）。

### 7.2 5000 期复算验证

数据：`pc28.help` 历史导出 `draws`（5000 期派生结果）+ `keno`（5000 期原始 20 码），期号范围 `3518890 → 3523889`（北京时间 2026-12-15 18:07:30 → 2026-12-28 04:53:00）。

验证脚本逻辑：逐期把 `keno` 的 20 码升序代入上式，与 `draws` 的 `开奖号码`（`a+b+c`）及 `和值` 比较。

```
checked 5000   mismatches 0   # 5000/5000
期号差集合   = {1}             # 全部连续 +1
大小/单双属性 = 全部与 sum 规则一致
形态分布     = 杂六3329 对子1339 顺子234 顺子*54 豹子44
间隔分布     = 210 秒 ×4986，2190 秒 ×13   # 每日约 04:00–04:30（BC 时间）维护
```

样本计算（第 3523888 期，来自 `evidence/live_probe.txt` 同期实测）：

```
Keno: 3,6,7,8,12,20,21,22,23,34,39,40,49,58,59,60,63,67,73,76
第一位 (6+12+22+39+58+63)=200 → 0
第二位 (7+20+23+40+59+67)=216 → 6
第三位 (8+21+34+49+60+73)=245 → 5
0+6+5 = 11  (小单)   ← 与 pc28.help /api/kj.json 完全一致
```

### 7.3 实时数据源

| 源 | URL | 本机实测 |
|---|---|---|
| BCLC 官方 | `https://www.bclc.com/services2/keno/nextdraw/`、`/services2/keno/draw/latest/10`、`/draw/<期号>/1` | **HTTP 403 Access Denied (Akamai)**，需加拿大 IP + 浏览器指纹 |
| PlayNow 官方 | `https://www.playnow.com/services2/keno/nextdraw/` | **HTTP 403**（Cloudflare 挑战） |
| pc28.help 镜像（本程序默认） | `https://pc28.help/api/keno.json?nbr=N`（N=1..100，最近 N 期原始 20 码 + countdown）、`/api/kj.json`（最新派生结果 + countdown） | **HTTP 200**，可直接用 |
| pc28.help 历史导出 | `/api/history/meta`、`/api/history/export?type=draws|keno&scope=limit&limit=5000&format=csv&prepare=1` → 轮询 `?job=` → `?job=&file=1` | 200，返回 ZIP，内含 5000 行 CSV |

`/api/keno.json?nbr=1` 实测返回示例（2026-12-28 04:57 左右）：

```json
{"countdown":"02:06","data":[{"nbr":"3523890","date":"2026-12-28","time":"04:56:30",
  "nbrs":"1,7,11,12,19,29,30,34,35,36,40,43,45,48,52,59,65,68,73,77","bonus":""}],"message":"success"}
```

`/api/kj.json` 同期：`{"nbr":"3523890","time":"04:56:30","number":"3+8+5","num":"16","combination":"大双"}`。

> 注：`pc28.help` 是第三方数据镜像，不是 APK 的官方接口；若它不可用，程序会保持离线重试并继续使用已缓存历史。有加拿大出口时可将 `jnd28_live.py` 的 `API_BASE`/解析函数替换为 BCLC 官方端点。

---

## 8. 统计检验：为什么只能做“推演”

对 5000 期数据（种子历史）做检验：

| 检验 | 统计量 | 判定 |
|---|---|---|
| 第一位数字均匀性 | χ² = 7.92（df=9，5% 临界 16.92） | 不显著 |
| 第二位数字均匀性 | χ² = 12.01 | 不显著 |
| 第三位数字均匀性 | χ² = 18.62（p≈0.03，三处比较中的单点波动） | 汇总后不显著 |
| 三位合并数字频率 | χ² = 13.16（df=9） | 不显著 |
| 和值 0–27 分布 vs 理论 | χ² = 23.03（df=27，临界 40.11） | 不显著 |
| 大/小比例 | 大 2465 / 5000 = 49.30%（z = −0.99） | 与 50% 无差异 |
| 单/双比例 | 单 2503 / 5000 = 50.06%（z = 0.08） | 与 50% 无差异 |
| 和值一阶自相关 | −0.0137（标准误 ≈0.0141） | 无序列相关 |
| P(下期大 \| 上期大) / P(下期大 \| 上期小) | 48.30% / 50.30% | ≈ 50% |
| P(下期单 \| 上期单) / P(下期单 \| 上期双) | 50.26% / 49.88% | ≈ 50% |
| “跟上一期大小”策略准确率 | 49.01% | 随机 |
| 最长连号 | 大 11、小 10、单 10、双 9 | 5000 期随机序列的正常范围 |

理论分布（3 个独立 0–9 数字之和，共 1000 种组合）：

```
和值  0  1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27
计数  1  3  6 10 15 21 28 36 45 55 63 69 73 75 75 73 69 63 55 45 36 28 21 15 10  6  3  1
概率 0.1% … 最高 7.5%（和值 13 与 14）
```

任何单一三码组合（如 `2 8 9`）概率都是 0.1%；任何单一和值最高 7.5%；大/小、单/双都是 50%。历史频率并不能改变下一期的概率——模型给出的“首选三码 0.149%”只是后验分布在 1000 个组合里相对最高的那个，绝对值仍然接近 0.1%。

**滚动回测（`JND28_Live.exe --backtest 2000`，每期只用此前 300 期训练）实测：**

```
测试区间      3521890 → 3523889 (2000 期)
和值首选命中  157/2000 = 7.85%   (理论最优单项 7.50%)
三码首选命中  1/2000  = 0.050%   (随机 0.100%)
大小命中      1032/2000 = 51.60%  (随机 50%，标准误 1.12%，+1.4σ 噪声)
单双命中      959/2000  = 47.95%  (随机 50%)
和值前五命中  732/2000 = 36.60%  (理论覆盖 36.50%)
测试期大占比  48.60%
```

结论：模型命中率与随机基准处于同一噪声水平；不存在能稳定击败赔率的“下期规律”。

---

## 9. 交付程序说明

**`JND28_Live.exe` v1.0.0** — 单文件 Windows 控制台程序，PyInstaller 打包，内嵌 5000 期种子。

数据流：

```
pc28.help /api/keno.json?nbr=100  ──► 100 期原始 20 码
        │  本地复算：sort → 位 2,5,8,11,14,17 / 3,6,9,12,15,18 / 4,7,10,13,16,19 之和取个位
        ▼
   三码 + 和值 + 大小单双 + 形态
        │  同时 GET /api/kj.json 交叉校验最新一期（issue / number / num）
        ▼
   合并进本地历史（种子 5000 期 + 每次抓到的增量，jnd28_history.json）
        ▼
   统计模型（位置数字后验：近 600 期指数衰减半衰期 120 + Dirichlet α=15，独立近似）
        ▼
   枚举 1000 个三码 → 和值/大小/单双/形态概率 → 首选三码 + 和值 + 备选 + 走势 + 回测
```

- 默认实时模式：每 2 秒轮询（`--interval` 可调），检测到最新期号变化立即刷新面板并响铃（TTY）；
- 非交互重定向时：首次同步成功打印完整面板，之后仅在新一期出现时追加 `[新开奖]` 与刷新面板（便于日志留档）；
- 面板包含：最新开奖（期号/时间/三码/和值/大小单双/形态）、距下期倒计时、自检状态、下期推演（首选三码、和值、概率、备选）、近 100 期走势（大小/单双/冷热/遗漏/形态）、最近 10 期、2000 期滚动回测；
- 校验：内置 5000 期与 `keno` 原始 20 码复算全部一致；运行时用 `kj.json` 校验最新期，不一致会标黄告警。

命令行参数（`--help`）：

```
--once            抓取一次并打印完整面板后退出
--watch           实时模式（默认）
--interval N      轮询间隔秒（默认 2）
--offline         不联网，只用内置/本地历史
--history N       打印最近 N 期
--backtest [N]    滚动回测最近 N 期（默认 2000）
--selftest        校验内置数据与模型
--json            配合 --once 输出 JSON
--export FILE     导出合并后的历史 CSV
--no-color / --no-save
```

测试记录（真实执行）：

| 测试 | 结果 |
|---|---|
| `JND28_Live.exe --selftest` | PASS：5000 期复算一致、期号全 +1、三码/和值/大小/单双概率合计均为 1.000000 |
| `JND28_Live.exe --once`（05:00:45） | 在线；最新 3523891 `5+7+4=16`（实时）；下一期 3523892，倒计时 02:47；校验 ✓ |
| `JND28_Live.exe --once --json` | 输出完整 JSON（latest/prediction/stats/backtest/verify/history_total） |
| `JND28_Live.exe --backtest 2000` | 见第 8 节，耗时 2.85 s |
| `JND28_Live.exe --watch --interval 2` | 后台自 04:57:16 运行：首帧第 3523890 期，**05:00:14 检测到新一期 3523891（5+7+4=16 大双）并自动刷新**；首选三码由 `2 8 9` 变为 `2 8 4`（和值 14）。完整日志见 `evidence/watch_live_log.txt` |
| `--once --offline` | 不联网正常输出本地推演面板 |

文件 SHA-256：`66ED7E8E6A949199A4F719518D0B542A35042085E28C16CFA174BC526FC61F81`

> 时效说明：实测镜像发布比名义开奖时间滞后约十余秒（第 3523891 期名义 05:00:00，05:00:14 首次可拉取，轮询间隔 2 秒）；程序以检测到新期号为准，不保证在开奖倒计时归零的同一秒拿到号码。

> PyInstaller 单文件会解压到 `_MEIxxxx` 临时目录。本程序用 `--runtime-tmpdir .` 打包：在 exe 所在/当前可写目录解压，退出自动清理，规避了受限环境系统 TEMP 不可创建子目录的问题。

---

## 10. 复现步骤

```powershell
# 1) 反编译（本机分析时使用；已有结果在 zmgj_work/jadx4）
java -Xmx4g -cp zmgj_work\tools\jadx\lib\* jadx.cli.JadxCLI -d zmgj_work\jadx4 --no-res zmgj_work\apk\classes4.dex

# 2) 解密配置并查看线路
python zmgj_work\scripts\decrypt_cfg.py

# 3) 复现签名并探测接口（token / 游戏目录 / lottery 401）
python zmgj_work\scripts\gen_evidence.py

# 4) 下载 5000 期派生结果与原始 Keno，验证算法
python zmgj_work\scripts\download_history.py
python zmgj_work\scripts\verify_algo.py       # checked 5000 mismatches 0

# 5) 统计检验
python zmgj_work\scripts\stats_for_report.py

# 6) 从源码重建 exe（需要 pyinstaller）
pip install pyinstaller
python -m PyInstaller --noconfirm --onefile --console --runtime-tmpdir . --name JND28_Live ^
  --add-data "deliver\jnd28\src\seed\history_seed.json.gz;." ^
  --distpath "deliver\jnd28" --workpath "zmgj_work\pyinstaller_build" --specpath "zmgj_work\pyinstaller_spec" ^
  "deliver\jnd28\src\jnd28_live.py"
```

## 11. 证据文件

| 文件 | 内容 |
|---|---|
| `evidence/app_config.decrypted.json` | 远程 app_config 解密后的完整 JSON（含 line 列表） |
| `evidence/MessageConfig.decoded.json` | 从 assets 解码的 24 个彩种对照表 |
| `evidence/live_probe.txt` | token 成功、加拿大28 目录/房间、lottery 接口 401、pc28.help 实测样本、BCLC 403 |
| `evidence/backtest_2000.txt` | exe 的 2000 期滚动回测输出 |
| `evidence/verify_5000.txt` | 5000 期 Keno→PC28 复算核对输出 |
| `evidence/stats_5000.txt` | 5000 期随机性统计检验输出 |
| `evidence/watch_live_log.txt` | exe 实时监控运行日志（含新开奖事件） |
| `evidence/sample_output.txt` | exe `--once` 的完整面板输出 |

## 12. 合规说明

- 本报告与程序仅用于**安全研究、逆向工程学习、概率统计与技术验证**。
- 未对 APK 服务端进行账号注册、登录爆破、投注、支付、提现或任何资金操作；对 lottery 接口的访问只到“验证其需要登录态”为止。
- 加拿大28 属于真金白银博彩玩法，不同司法辖区法律不同；请自行确认所在地法律，勿将本工具用于非法用途或投入无法承受的资金。程序中的统计模型不构成任何收益承诺。
