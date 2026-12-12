# MatrixStudio｜点阵工作台

为单色 OLED 制作文字、图标和界面资源，支持逐字调参、点阵编辑、自由布局与嵌入式数组导出。

**[下载 Windows 版](https://github.com/shi-de/MatrixStudio/releases/latest)** · **[使用指南](docs/v3-user-guide.md)** · **[反馈问题](https://github.com/shi-de/MatrixStudio/issues)**

MatrixStudio 是面向嵌入式开发的 Windows 离线点阵工具，v1.0.0 为初始正式版。文字、图片和工程处理均在本机完成，下载包无需安装 Python。V3 工作台、CLI、工程格式及旧工程迁移接口保持兼容，不作为公开发行版本历史。

<img width="1918" height="1022" alt="image" src="https://github.com/user-attachments/assets/df5dcb17-b6e7-4bb3-827d-4606e3268b09" />

## 下载与运行

1. 从 [Releases](https://github.com/shi-de/MatrixStudio/releases/latest) 下载 `MatrixStudio-1.0.3-win64.zip`，使用同页外部 `SHA256SUMS.txt` 校验 ZIP 的 SHA-256。
2. 完整解压，保留 `MatrixStudio.exe` 同目录的 `_internal`、说明和许可证文件。
3. 双击 `MatrixStudio.exe`，新建文字或导入图片，放入 OLED 布局。
4. 进入“字节 / 导出”，检查正式点阵并复制或导出数组。

- **更新注意：**v1.0.3 修复关于窗口将旧缓存误标为最新正式版的问题：缓存明确标注成功查询时间及无法确认当前 Latest，低于当前安装版本时单独提示。自动更新对临时网络/TLS 中断、超时及 GitHub 短时服务错误仍有限重试，失败显示阶段和原因，原安装不会被替换。早期旧安装须手动下载完整包、校验并完整替换程序目录，详见[旧安装迁移说明](docs/legacy-migration.md)。

启动时自动检查不等于自动安装。更新检查和安装均使用官方 GitHub，无需登录或 Token；点击“下载并更新”后先校验完整包 SHA-256，再安全解压到临时目录。只有准备成功、你确认并通过工程/草稿保存检查后，程序才安排退出，用新完整目录替换原路径，旧目录移至同级 rollback 目录保留；助手检测到替换或启动命令失败时尝试恢复旧安装。请备份用户工程，勿只覆盖 EXE。

## 主要功能

- **文字取模与逐字调节**：选择本地字体，调整字号、单元、基线、偏移和效果；支持逐字继承与独立设置。
  
<img width="1180" height="799" alt="image" src="https://github.com/user-attachments/assets/4ae139b5-515e-48c7-a9ae-fbdabd63b462" />

- **图片处理与像素编辑**：新图片默认按比例完整缩入当前 OLED，小图不放大；原始副本保留，基础点阵仍可手动调整。支持裁剪、旋转、黑白效果和像素修整。
  
<img width="1180" height="830" alt="image" src="https://github.com/user-attachments/assets/40624ea8-ac2b-4501-9dbe-a95be2770228" />
<img width="1180" height="826" alt="image" src="https://github.com/user-attachments/assets/2ede6565-c8a7-4972-ad4f-79d85dd34a82" />

- **OLED 自由布局**：同一元素多次放置，支持位置、对齐、分布、层级、编组、拆字和撤销重做。
  
<img width="1918" height="1017" alt="image" src="https://github.com/user-attachments/assets/d2f78c8c-ce30-4b9d-8a28-c28166bd7d7a" />

- **字节检查与导出**：检查排列、位序及极性，导出独立资源、整页、部件和资源包，支持 C51 输出及 u8g2 转换入口。
  
<img width="1204" height="764" alt="image" src="https://github.com/user-attachments/assets/50796eae-7097-4691-a022-ae6e13b6cf38" />
<img width="1204" height="764" alt="image" src="https://github.com/user-attachments/assets/fe3a84db-cd5b-4931-bf0c-f063a281736f" />

- **动画与刷新预览**：查看渐显、闪烁、滑入，以及整屏、分页和 tile 的软件刷新过程。
  
<img width="1192" height="758" alt="image" src="https://github.com/user-attachments/assets/2925c807-b78c-44f1-acde-5ce9bdf784b4" />

- **工程与草稿管理**：保存参数、布局及手工像素；切换工作区保留草稿，应用后一次撤销，支持预设与旧工程迁移。
- **本机主题设置**：跟随系统、浅色或深色，五种预设强调色及自定义颜色；实时预览后应用或取消，主题不改变点阵与导出。
  
<img width="620" height="680" alt="image" src="https://github.com/user-attachments/assets/8157adcb-49d8-4600-9319-17d58e680931" />

左侧常驻工作区为 **OLED 布局、字节 / 导出、动画预览**。文字和图片参数使用临时编辑视图，专业参数与像素编辑在独立窗口中完成。文字打开或试算后默认编辑草稿，同尺寸参数重算保留手工修改点；图片恢复打开编辑器时的参数，而非使用文字的继承语义。

## 从源码运行

需要 Python 3.11 或更高版本。在 PowerShell 中执行：

```powershell
python -m pip install -e ".[dev]"
.\start.ps1
# 或安装后运行 matrixstudio / python -m fontstudio
# 显式打开项目：.\start.ps1 --project .\project.fontproj
```

默认桌面入口启动当前工作台。命令行子命令仍可独立使用：

```powershell
python -m fontstudio --help
python -m fontstudio inspect .\project.fontproj --target independent
python -m fontstudio build .\project.fontproj --target page -o .\generated --allow-warnings
```

## 测试与构建

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q tests -k 'v3_ or test_about or test_updates'
# 正式包构建会运行 Windows 原生冻结烟测；输出目录必须全新。
$env:QT_QPA_PLATFORM = 'windows'
powershell -ExecutionPolicy Bypass -File .\build-v3-preview.ps1 -Release -OutputSubdirectory matrixstudio-1_0_3-candidate
```

正式包输出到 `dist/releases/<目录名>/MatrixStudio`。构建脚本保留预览构建兼容入口，正式发行使用 `-Release` 和 `MatrixStudio.spec`。

## 使用范围

- 支持单色点阵 OLED 的资源制作；动画和整屏／分页／tile 刷新均为软件模拟。
- 导出的数组需配合目标工程的显示函数使用，不包含 OLED 初始化或 I²C/SPI 驱动。
- u8g2 转换需自行提供本地转换器；不捆绑字体文件或第三方转换器。
- 字体来源使用本地路径和哈希记录，缺失或变化时需明确重新选择。迁移旧项目时请保留原文件备份。
- 发布前必须完成相关自动化回归、850×560 窗口检查，以及正式冻结 EXE 的 Windows 原生 100%／150% 烟测（`platform=windows`、`device_pixel_ratio=1.0/1.5`），并恢复原屏幕设置；实际结果以本版核验记录为准。Keil 目标编译、MCU/OLED 实屏和干净 Windows 安装尚未验证。

## 许可证

源码采用 [MIT 许可证](LICENSE)。第三方依赖及其许可证见 [第三方声明](THIRD_PARTY_NOTICES.md) 和发行包的 `licenses` 目录。
