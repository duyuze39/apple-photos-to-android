# apple-photos-to-android (`ap2a`)

[![CI](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml/badge.svg)](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**简体中文** | [English](README.md)

**面向苹果照片与 iCloud 图库的确定性安卓迁移工具：完整保留 Apple HDR 增益图（转为 Ultra HDR / ProXDR）、实况照片（适配主流安卓及 OPPO / 荣耀私有封装）、原始拍摄信息与相册层级，并在结束后由独立审计模块逐一核验。**

<br>

### **为什么需要它：补齐开源生态中缺失的那一截**

从 iPhone 换到安卓（尤其是国产旗舰）时，照片迁移最容易卡在「导得出来，但留不住灵魂」的断层上。现有的开源工具大多只解决单点环节：

| 开源工具类型 | 代表项目 | 擅长解决 | 仍然缺失的环节 |
|---|---|---|---|
| **整库导出工具** | `osxphotos` / `icloudpd` | 读取 Apple Photos 或 iCloud，导出原图与目录 | 不做 Ultra HDR 转换与安卓实况封装 |
| **通用动图封装** | `MotionPhoto2` / `Live2MotionPhotos` | 把静态图与视频合成为 Google/Samsung 动图 | 缺乏整库编目、相册路由、视频色域/流级核验 |
| **Apple HDR 转换** | `Apple-photo-to-UltraHDR-motion-photo` | 将 Apple HDR Live Photo 转为标准 Ultra HDR 动图 | 无 OPPO / 荣耀实机私有格式适配与审计状态机 |
| **单一厂商工具** | `video-to-live-photo-honor` | 为荣耀生成 60 字节 LIVE 尾缀动图 | 不处理 Apple HDR 增益图与 `StillImageTime` 对齐 |
| **`ap2a`（本项目）** | **`apple-photos-to-android`** | **只读编目 + HDR 数学转换 + 国产旗舰适配 + 音视频核验** | **开箱覆盖从原库快照到 `DCIM`/`Pictures` 交付的完整闭环** |

<br>

### **工作流与容器结构**

为了避免「转码跑到一半中断、相册重名覆盖、甚至误改原图库」，`ap2a` 将整库迁移严格拆成三个物理隔离阶段：

```mermaid
flowchart LR
    S["只读数据源<br/>.photoslibrary / 文件夹 / Manifest"] --> P["ap2a plan<br/>SQLite 快照 + ContentIdentifier 配对 + 路由"]
    P -->|"plan.json（含校验哈希）"| R["ap2a run --workers N<br/>多线程转换 + 结构核验 + 原子发布"]
    R -->|"canonical/ + results/"| D["交付目录<br/>DCIM/Camera + Pictures/"]
    S --> A["ap2a audit<br/>独立重建期望清单并全量复核"]
    D --> A
```

在容器层，生成文件遵循两条严格规范的字节布局：

- **`standard` 与 `oppo` 模式**：`[主图 JPEG（ICC + EXIF + GContainer/ISO 21496-1 + MPF）]` + `[增益图 JPEG]` + `[标准 MP4 视频（直至 EOF）]`
- **`honor` 模式（实验性）**：`[主图 JPEG]` + `[增益图 JPEG]` + `[标准 MP4 视频]` + `[60 字节 ASCII v2 LIVE 尾缀]`

<br>

### **快速上手**

#### **方式一：Docker 一键运行（免编译 C++ 依赖）**

不想自己安装 CMake 编译 `libultrahdr 2.0+` 或升级系统版 ExifTool 时，Docker 是最省心的入口（已内置 Python 3.12、ExifTool 13.59、FFmpeg 与官方 `libultrahdr` v2.0.0）：

```bash
docker build -t ap2a:latest .
docker run --rm ap2a:latest doctor

# 1. 先用 30 张照片试跑规划（输入目录以只读方式挂载）
docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest plan --input /data/input --target oppo --work /data/work --output /data/output --limit 30

# 2. 并发执行转换（中断后可重复运行断点续传）
docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest run --work /data/work --workers 4

# 3. 独立核验全部交付文件、哈希、EXIF 与视频流
docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest audit --work /data/work
```

#### **方式二：本机 CLI 安装（适合 macOS 直接读取系统照片库）**

本机运行需先备好 Python 3.10+、**ExifTool ≥ 13.49**、**Google `libultrahdr`（`ultrahdr_app`）≥ 2.0.0** 以及 **FFmpeg**（完整安装指引见 [docs/setup.md](docs/setup.md)）：

```bash
pip install -e .
ap2a doctor
ap2a profiles
```

直接从 macOS `.photoslibrary` 只读快照迁移（先用 `--limit 30` 验证实机效果再全量导出）：

```bash
ap2a plan --library ~/Pictures/"Photos Library.photoslibrary" \
  --target oppo --limit 30 --work ./work --output ./delivery
ap2a run --work ./work --workers 4
ap2a audit --work ./work
```

单张照片快速转换与结构自检：

```bash
ap2a convert IMG_0001.HEIC IMG_0001.jpg --video IMG_0001.MOV --compatibility oppo
ap2a verify IMG_0001.jpg --json
```

#### **方式三：作为 AI Agent Skill 挂载使用**

仓库根目录附带符合通用规范的 [SKILL.md](SKILL.md)。接入支持 Skill 的 AI 编码或办公助手后，可以让它代为调用 `doctor → plan --limit → run → audit`，读取结构化 JSON 报错并汇报阻塞项。

<br>

### **常用参数与相册策略**

- **目标兼容档位（`--target` / `--compatibility`）**：
  - `standard`：遵循 Google Ultra HDR 与 Android Motion Photo 1.0 标准（默认命名 `IMG_YYYYMMDD_HHMMSS`），适合 Google Photos、Pixel、三星及通用安卓。
  - `oppo`：针对 ColorOS 校准（默认命名 `IMGYYYYMMDDHHMMSS`），在保留标准双图 Ultra HDR MPF 的前提下写入 `GCamera` / `OpCamera` XMP 与字节精确的 `oplus_12913213696\0` 标记，保留实况音频。
  - `honor`（实验性）：保留静态 Ultra HDR 并追加 MP4 与荣耀 60 字节 `v2` LIVE 尾缀，基于 FFmpeg 解码帧时间戳对齐封面帧与 1 秒预览窗（不同版本 MagicOS 音频表现与边界停顿需先小批量实机核对）。
- **相册放置策略（`--album-mode`）**：
  - `albums-only`（默认）：归入自定义相册的照片只放在 `Pictures/<相册名>/`（保留多相册归属）；未归入其他相册的截图放 `Pictures/Screenshots/`；其余普通照片放 `DCIM/Camera/`。
  - `camera-and-albums`：非截图照片除保留在 `Pictures/<相册名>/` 外，在 `DCIM/Camera/` 中也保留一份完整时间线副本。
  - `flat-camera`：忽略用户相册分类，普通照片统一归入 `DCIM/Camera/`，截图归入 `Pictures/Screenshots/`。
- **并发与命名（`--workers` / `--naming`）**：支持 `--workers 4`（或 `--workers 0` 自动并发）加速大规模图库转换；支持 `--naming profile|compact|underscored` 覆盖默认时间戳命名格式。

<br>

### **克制的承诺与已知边界**

对私人照片做迁移工具，比起「什么都号称支持」，明确说清不做什么更重要：

- **生成文件是面向安卓相册的兼容衍生物，而非原始归档替代品**：请务必保留原始 Apple `.HEIC` + `.MOV` 文件，不承诺可以从安卓导出图无损回传 Apple 生态。
- **绝不凭空编造 HDR 或静默降级**：若图像缺失完整的 Apple MakerNote 33/48 或 `HDRGainMapHeadroom` 元数据，程序会显式阻断而不是伪造亮度或偷偷压成 SDR。
- **绝不触发隐式 iCloud 下载或拿缩略图凑数**：纯云端占位文件（`SF_DATALESS`）或缺失的已编辑渲染图会被精确记录为 Blocker。
- **文件校验通过不等于所有手机版本已通过实测**：`ap2a audit` 证明容器结构、Google `libultrahdr` 解码、EXIF 拍摄字段与视频流包级无损成立；真正搬家前，仍建议通过 USB / exFAT 移动盘无压缩拷入几十张样张到目标手机相册实地确认。

更多数学推导、容器不变量与新厂商插件扩展模板，请查阅 [docs/format-and-fidelity.md](docs/format-and-fidelity.md)、[docs/compatibility.md](docs/compatibility.md) 与 [CONTRIBUTING.md](CONTRIBUTING.md)。欢迎小米 HyperOS、vivo OriginOS、三星 One UI 用户贡献新 Profile 插件或提交实机反馈。

## 开源协议

基于 [MIT License](LICENSE) 开源。
