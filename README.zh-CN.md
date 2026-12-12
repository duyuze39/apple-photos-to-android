<div align="center">

# Apple Photos to Android（ap2a）

**想从 iPhone 换到安卓手机，但被几十上百 G 的相册迁移卡住？这次彻底解决。**

**无论是 Live 实况还是 HDR gainmap，甚至连相册分类都能完美迁移！**

**简体中文** · [English](README.md)

[它能做什么](#它能做什么) · [快速上手](#快速上手) · [参数与相册](#常用参数与相册策略) · [设备兼容](#设备兼容) · [工具对比](#和其他工具比) · [已知边界](#已知边界)

[![CI](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml/badge.svg)](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/duyuze39/apple-photos-to-android)](https://github.com/duyuze39/apple-photos-to-android/releases)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

<img src="assets/banner-zh.png" width="880" alt="示意图：左边一个苹果，右边一个安卓机器人。照片从库迁到手机。三个错落的标签：实况照片完美保留、HDR完美保留、相册分类完美保留。不是真实照片。">

</div>

## 它能做什么

- **实况照片会转成动态照片。** 在标准安卓和 OPPO 上，点开仍然会动。荣耀 / MagicOS 仍是实验性的，先小批量在手机上确认。
- **HDR gain map 会转成 Ultra HDR。** 换到安卓相册后，HDR 还在。照片里没有这份数据时，转换会停止，不会编造亮度。
- **相册分类会保留。** 原来在相册里的照片，仍按相册分开存放。拍摄时间也保留。
- **照片图库可以直接作为输入。** 支持 Mac 上的「照片」图库（`.photoslibrary`）、已经导出的文件夹，或一份清单。源文件不会被修改。
- **可以试跑、续跑，并单独核对。** `plan --limit` 先跑一小批，中断后再次 `run` 会接着跑，`audit` 再单独检查结果。
- **可以作为 Agent Skill 使用。** [`SKILL.md`](SKILL.md) 让助手检查环境、试跑、迁移，再核对结果。

## 快速上手

本机运行需要 Python 3.10+、ExifTool 13.49 或更新、Google `libultrahdr`（`ultrahdr_app`）2.0.0 或更新，以及 FFmpeg。目前没有 PyPI 包。Homebrew、`uv`、`pipx` 的装法见 [docs/setup.md](docs/setup.md)。

迁移前先跑 `ap2a doctor`，确认这三样工具都在。`--work` 和 `--output` 必须是空目录，并且不要放在源目录里面。

```bash
git clone https://github.com/duyuze39/apple-photos-to-android.git
cd apple-photos-to-android
pip install -e .

ap2a doctor
ap2a profiles

# 先试 30 张。手机不是 OPPO 时，把 oppo 换成 standard 或 honor。
ap2a plan --library ~/Pictures/"Photos Library.photoslibrary" \
  --target oppo --limit 30 --work ./work --output ./delivery
ap2a run --work ./work --workers 4
ap2a audit --work ./work
```

导出的文件夹用 `--input`，不用 `--library`。JSON 清单用 `--manifest`。

不规划整库、只转一对文件时：

```bash
ap2a convert IMG_0001.HEIC IMG_0001.jpg --video IMG_0001.MOV --compatibility oppo
ap2a verify IMG_0001.jpg --json
```

### 用 Docker

不想在本机安装 ExifTool、`libultrahdr` 和 FFmpeg 时再用 Docker。第一次 `docker build` 会把这些工具编译进镜像（Python 3.12、ExifTool 13.59、FFmpeg、`libultrahdr` 2.0.0）。直接读 macOS 的 `.photoslibrary`，本机安装更稳妥。Docker 适合已经导出的文件夹或清单。

```bash
docker build -t ap2a:latest .
docker run --rm ap2a:latest doctor

docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest plan --input /data/input --target oppo --work /data/work --output /data/output --limit 30

docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest run --work /data/work --workers 4

docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest audit --work /data/work
```

### 作为 Agent Skill

把仓库交给能读 [Agent Skill](SKILL.md) 的助手。它应按 `doctor`、`plan --limit`、`run`、`audit` 的顺序执行，并用 JSON 里的阻塞项汇报，而不是自己另写一套转换。

## 迁移怎么进行

```mermaid
flowchart LR
    S["只读来源<br/>.photoslibrary<br/>文件夹或清单"] --> P["ap2a plan<br/>快照、配对、路由"]
    P -->|"带校验和的 plan.json"| R["ap2a run --workers N<br/>转换并写入"]
    R --> D["交付目录<br/>DCIM/ 与 Pictures/"]
    S --> A["ap2a audit<br/>独立再核对"]
    D --> A
```

每个文件里有什么：

- **`standard` 和 `oppo`：** 主图 JPEG（ICC、EXIF、GContainer / ISO 21496-1、MPF），然后是增益图 JPEG，然后是一直到文件末尾的 MP4。
- **`honor`（实验性）：** 同样的静图和增益图，然后是 MP4，再加 60 字节的 ASCII `v2` LIVE 尾缀。视频不到文件末尾，所以这不是 Android Motion Photo 1.0。

## 常用参数与相册策略

### 目标机型

`plan` 用 `--target`，`convert` 用 `--compatibility`。

- `standard` 遵循 Google Ultra HDR 和 Android Motion Photo 1.0。默认命名像 `IMG_YYYYMMDD_HHMMSS`。适合 Google Photos、Pixel、三星和通用安卓。
- `oppo` 是按 ColorOS 校准的一档。默认命名像 `IMGYYYYMMDDHHMMSS`。保留双图 Ultra HDR MPF，写入 `GCamera` / `OpCamera` XMP 和字节精确的 `oplus_12913213696\0` 标记，并保留实况里的声音。
- `honor` 是实验性的。保留静态 Ultra HDR，附上 MP4 和荣耀 60 字节的 `v2` LIVE 尾缀，并用解码得到的时间戳把封面帧对齐到 1 秒预览窗。不同版本的 MagicOS，声音和两端的停顿都不一样，先在手机上试一小批。

### 相册放在哪

`--album-mode` 决定目录。

- `albums-only`（默认）。进了用户相册的照片只写到 `Pictures/<相册名>/`，属于几个相册就放几份。没有另外归入相册的截图去 `Pictures/Screenshots/`。其余进 `DCIM/Camera/`。
- `camera-and-albums`。不是截图的照片会再复制一份到 `DCIM/Camera/`，相机胶卷仍是一条完整时间线；有相册时，`Pictures/<相册名>/` 里也保留。截图不会复制进 `DCIM/Camera/`。没有相册的截图去 `Pictures/Screenshots/`。
- `flat-camera`。忽略用户相册。普通照片统一进 `DCIM/Camera/`，截图进 `Pictures/Screenshots/`。

### 并发和文件名

- `--workers 4` 并行转换。默认是 1。`--workers 0` 自己选并发数，最多 4 个。再次执行 `run` 会从检查点续跑。
- `--naming profile`（默认）用该档位自己的格式：`oppo` 是紧凑的 `IMGYYYYMMDDHHMMSS`，`standard` 和 `honor` 是 `IMG_YYYYMMDD_HHMMSS`。`compact` 和 `underscored` 会覆盖所有档位。单独的视频用 `VID` 前缀。同一秒里的重名会加上 `_01`、`_02`。

## 设备兼容

| 配置 | 适合的系统 | 默认命名 | 状态 | 说明 |
|---|---|---|---|---|
| `standard` | Google Photos、Pixel、三星、通用安卓 | `IMG_YYYYMMDD_HHMMSS` | `standard` | Android Ultra HDR 与 Motion Photo 1.0（`Camera:` 命名空间） |
| `oppo` | OPPO / ColorOS / 一加（ProXDR 与 O-Live） | `IMGYYYYMMDDHHMMSS` | `calibrated` | `GCamera` 与 `OpCamera` XMP、原始的 `oplus_12913213696\0` UserComment、双图 Ultra HDR MPF |
| `honor` | 荣耀 / MagicOS | `IMG_YYYYMMDD_HHMMSS` | `experimental` | 静态 Ultra HDR、MP4，以及 60 字节 `v2` LIVE 尾缀。声音和系统版本因手机而异 |

`standard`、`calibrated`、`experimental` 就是 `ap2a profiles` 打印出来的状态。荣耀保持 experimental。

配置是 Python 类，也可以用 entry point 做成第三方插件。小米 HyperOS、vivo OriginOS、三星 One UI 还没有内置配置。参见 [CONTRIBUTING.md](CONTRIBUTING.md)、[docs/format-and-fidelity.md](docs/format-and-fidelity.md) 和 [docs/compatibility.md](docs/compatibility.md)。

## 和其他工具比

下面每个项目覆盖的是搬家里的不同一段。这张表只说明这个差别。ap2a 不代替下载器，也没有覆盖每一款安卓相册。

| 项目 | 图库和相册 | HDR 增益图转为 Ultra HDR | 实况配置 | 流核对 | 可续跑，并单独审计 |
|---|---|---|---|---|---|
| `osxphotos` / `icloudpd` | 有 | 无 | 无 | 无 | 只导出 |
| `MotionPhoto2` / `Live2MotionPhotos` | 无 | 无 | 标准安卓 | 基本封装 | 无 |
| `Apple-photo-to-UltraHDR-motion-photo` | 无 | 有 | 标准安卓 | 基本 | 无 |
| `video-to-live-photo-honor` | 无 | 无 | 荣耀 v2 尾缀 | 无 | 无 |
| `ap2a` | 有（`Photos.sqlite`、文件夹、清单） | 有（Rec.709 到 log2 增益，ISO 21496-1） | `standard`、`oppo`、`honor`（实验性），另有插件接口 | CICP 色彩、PTS/DTS、NAL 哈希 | 有（`plan`、`run`、`audit`） |

## 已知边界

写出来的是手机能用的派生文件，不是归档替代品。

- **请留下 Apple 原件。** `.HEIC` 和 `.MOV` 仍是主备份。这里不承诺把安卓上的结果无损搬回 Apple 照片。
- **不编造 HDR。** 缺少 MakerNote 33/48 或 `HDRGainMapHeadroom` 时，转换会停下来，而不是猜一个亮度，或悄悄变成 SDR。
- **不偷偷下载 iCloud，也不用缩略图充数。** 纯云端占位（`SF_DATALESS`）和缺失的编辑成片会记成阻塞项。
- **审计通过，还不等于这台手机认了。** `ap2a audit` 核对容器、哈希、EXIF、`libultrahdr` 解码和视频流。正式搬家前，用 USB 或 exFAT 拷一小批，不要经过聊天软件压缩，在手机自带相册里看一眼。

## 路线图

还没做：

- [ ] Apple JPEG 增益图 HDR（`APPLE_HDR_JPEG_UNSUPPORTED`）
- [ ] DNG / RAW 内嵌预览，或一条参考显影路径
- [ ] 慢动作、循环、往返这几种实况
- [ ] 社区配置：小米 HyperOS、vivo OriginOS、三星 One UI

## 开源协议

MIT。见 [LICENSE](LICENSE)。

The Android robot is reproduced or modified from work created and shared by Google and used according to terms described in the Creative Commons 3.0 Attribution License.
