# 酷水云音乐 Android 个人自用版

APK 提供热门歌曲搜索、歌词、收藏、队列和原生音频播放。手机使用自己的网络访问 Neko 歌姬计划、Jamendo 和 GD 音乐台，电脑可以关机。收藏和播放进度保存在手机里。

首页按手机当前年月查找汽水音乐公开歌单，只选最相关的一张。明确标注当月的榜单优先，其次是当年持续更新的热歌榜。App 通过 Neko 的歌单详情接口或汽水音乐公开分享页读取曲目，再按歌名和歌手匹配 Neko 音源，最多展示 20 首。结果缓存到当天结束。点首页的刷新图标可重新查找榜单，刷新失败时保留上次成功获取的结果。

## 安装与上网

1. 安装 `app/build/outputs/apk/debug/app-debug.apk`。这是调试签名包，最低要求 Android 8.0，包含 ARM64 手机和 x86_64 模拟器版本。
2. 打开 App，进入 **搜索**，输入歌名和歌手，例如 `晴天 周杰伦`，点击对应专辑的歌曲即可播放。搜索和播放可用性取决于手机网络和在线曲库收录情况。
3. 如需通过 HTTP 代理连接曲库，打开首页右上角 **网络设置**，填写手机代理软件显示的地址和端口。保存后推荐、搜索、歌词、封面和音频均使用该代理。更改代理会暂停当前播放。

网络设置支持无需认证的 HTTP 代理。

安卓播放服务会保存播放队列、播放模式和进度。锁屏或播放器页面被回收后，服务仍按播放模式接续歌曲，也可以通过通知栏或蓝牙耳机切歌。重新打开 App 会同步正在播放的曲目和进度。如果系统结束了整个播放服务，再打开 App 会恢复到上次保存的位置并等待手动播放。

播放时可在锁屏或通知栏媒体卡片点心形按钮收藏或取消收藏，状态会同步到「我的音乐」和播放器。部分设备需要展开媒体卡片。升级后首次打开 App 会迁移本机已有的收藏。

## 音源与许可

本程序由 Neko歌姬计划 API 提供技术支持。当前 APK 用于个人自用。向公众提供接入版本时，需要另行遵守接口的开源、署名、源码公示和公开应用的语言要求。详见 [Neko 歌姬计划 API 文档](https://github.com/FantasyNetworkCN/NekoMusicDocs) 和[许可及附加条款](https://github.com/FantasyNetworkCN/NekoMusicDocs/blob/main/LICENSE)。

在 App 的 **网络设置 → Jamendo Client ID** 填写并保存为本应用申请的 Client ID。配置后，Jamendo 参加统一歌曲搜索和播放重试。[Jamendo 开发者后台](https://devportal.jamendo.com/)

Jamendo 曲目结果显示创作者、作品页和 Creative Commons 许可证。播放器按曲目 ID 重新获取官方播放地址，并检查作品许可。歌词可能只有纯文本，也可能未提供。详见 [Jamendo Tracks API](https://developer.jamendo.com/v3.0/tracks) 和 [Jamendo API 使用条款](https://devportal.jamendo.com/api_terms_of_use)。

歌曲搜索同时查询 Neko、GD 首选曲库和已配置的 Jamendo。每次向一个 GD 曲库请求至多 6 条候选。首轮没有可播放的匹配结果时，再尝试另外两个 GD 曲库。GD 的网易云曲库暂时不可用时，搜索会尝试从网易云公开目录获取歌曲资料，再验证音频。可以在 **网络设置 → GD 音乐台曲库** 选择首选曲库，默认网易云音乐。搜索、封面、歌词和音频地址解析共享每五分钟 50 次请求的公开配额。GD 音乐台仅供本人学习参考，严禁下载、传播或商用。[GD 音乐台 API](https://music-api.ucds.me/api)

歌曲搜索会把能确认的同一录音合并成一条。第一批音源通过检查后，歌曲会先出现在列表里，其余结果随后补齐。搜索结果自带的音源失败后，也会按歌名、歌手和已有的专辑或时长验证音乐巢居的同版本备用音源。部分音源超时或尚未完成检查时，可以点「重试」，已确认的歌曲仍可播放。

点播优先尝试最近两分钟内通过搜索检查的音源。检查已过期或音源失败时，会继续尝试已匹配的音源，再按歌名、歌手和已有的专辑、时长查找同一录音。自动切换会尽量从断点续播。播放 Jamendo 曲目时，播放详情提供作品和许可证链接。

GD 的网易云尝试之后，可使用音乐巢屋的公开播放页作为备用。Jamendo 播放要求提供整首音频且作品许可可核验。

播放详情始终使用唱片界面。所有可用的纯音频音源都失败时，播放详情会显示失败提示。

## QQ 音乐推荐

用平时听歌的 QQ 音乐账号生成 `qmk-` 开头的 API Key，打开 App 的「网络设置」，在「QQ 音乐 API Key」填入并保存。首页有「每日推荐」和「猜你喜欢」两个入口，分别打开各自的推荐列表。 [获取 API Key](https://y.qq.com/n/ryqq_v2/qqmusic_skills) · [QQ 音乐推荐接口说明](https://github.com/tencentmusic/qqmusic-skills/blob/main/qqmusic/discover.md#每日推荐与猜你喜欢)

点匹配到音源的歌曲可在黑胶播放器里播放。「播放全部」将匹配到的曲目加入播放队列并开始播放。缺少匹配音源的歌曲仍显示在列表里。

## 心动模式

点首页的「心动模式」直接进入唱片页。推荐按每批最多 14 首准备，进入本批倒数第二首时（满批为第 13 首），根据截至当时的收听、听完和快速跳过等反馈在后台预取下一批。下一批匹配完成后会预缓冲第一首音频，切歌时优先使用已准备好的播放器。歌曲逐首播放，唱片页只显示当前歌曲。已有的最近播放可用于首次选歌，收听记录较少时先从热门歌曲中选。

进入心动模式会暂时挂起原播放队列。点唱片页左上角或用系统返回退出后，恢复原队列、当前曲目、播放进度和播放状态。

选曲参考汽水音乐公开热歌歌单、网易云热歌榜和歌手热门作品。匹配和播放复用现有音源，包括 Neko、GD 音乐台的网易云、JOOX 和哔哩哔哩，以及已配置的 Jamendo。音乐巢屋（MusicTrove）参与同一录音的备用播放。收听计数和歌曲排序留在手机，查询热门作品和匹配音源时使用必要的歌手和歌曲资料。

## 构建与检查 APK

从仓库的 `douyin-music/android/` 目录运行。构建需要 JDK 17 或 22、Android SDK Platform 35、Python 3.13 和项目内的 Gradle Wrapper。构建时下载 Chaquopy 和 Python 依赖，APK 包含所需的运行时。

```powershell
.\gradlew.bat :app:verifyDebugApkAssets
```

产物为 `app/build/outputs/apk/debug/app-debug.apk`。`verifyDebugApkAssets` 检查打包后的界面资源。Gradle 从相邻的 `../web` 打包界面，并加入安卓播放适配层和网络设置。安卓端的曲目查询和音频处理位于 `app/src/main/python`，运行在手机上。

## 真机冒烟检查

从 `douyin-music/android/` 目录运行。手机开启 USB 调试并授权后，用 `adb devices -l` 找到状态为 `device` 的设备序列号。如果命令行找不到 `adb`，可用 Android SDK 下的 `platform-tools/adb.exe` 完整路径运行同一命令。

```powershell
adb devices -l
$serial = Read-Host '输入设备序列号'
powershell -ExecutionPolicy Bypass -File .\tools\smoke-android.ps1 -Serial $serial
```

脚本会重新构建并检查 APK，安装到指定设备，核对已安装版本并启动应用。启动后在手机上搜索一首曲目并播放，确认能听到声音后，在脚本提示时输入 `PASS`。

只需在本机生成并检查 APK 时，运行以下命令。此模式无需连接设备，并会输出 APK 的版本、路径和 SHA-256。

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\smoke-android.ps1 -BuildOnly
```
