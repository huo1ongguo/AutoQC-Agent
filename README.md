# AutoQC Agent

AutoQC 是一个离线多模态数据质检工具。它读取每段样本的契约，选择文件、视频、时序与传感器检查工具，记录执行证据，并生成可复核的报告。

桌面版支持批量选择、条件追查、暂停与断点续跑、历史报告、按样本筛选及 PDF 下载。检查使用本地确定性规则，无需 API 密钥或在线模型服务。

## 快速开始

推荐 Windows x64、Python 3.11（包含 Tk）和带 libx264 的 FFmpeg。确保 ffmpeg 和 ffprobe 均已加入 PATH。在仓库根目录执行以下命令。

~~~powershell
python -m pip install -r src/requirements.txt
ffmpeg -version
ffprobe -version
python -B src/desktop.py
~~~

在桌面窗口点击“选择文件夹…”，选择有权使用的数据集，勾选样本后点击“启动质检”。没有数据时也可以启动程序。仓库不包含原始样本、衍生副本、执行日志、预置报告或第三方可执行文件。

## 生成异常样例

选择外部题包根目录，点击 **生成异常样例…** 并确认。程序自动创建 6 组异常及 3 组正常对照，启动验证并显示命中情况。“启动质检”仅检查已有数据。生成实验使用配套题包的 clip_01 和 clip_04，支持命令行指定题包路径。

[阅读完整操作指南、九组用例与结果说明](异常样例生成指南.md)

## 输入约定

程序支持以下结构的数据集、episodes 目录或独立样本目录。文件名和时钟映射由各段的 data_contract.json 指定。

~~~text
dataset/
├── manifest.json
├── files_manifest.json
├── checksums.sha256
└── episodes/
    └── sample_01/
        ├── data_contract.json
        ├── video.mp4
        ├── video_frames.csv
        └── sensor/emf.jsonl
~~~

契约字段包括 video、video_timestamps、time_unit（second）、sensor、sensor_required、sensor_time_field、sensor_time_mapping.offset_s 和 validity。帧表需包含 frame_idx 和 video_time_s。支持原始磁传感器载荷及五指姿态两类记录。跨模态检查将传感器时间减去契约偏移量，再计算最邻近帧的匹配差。独立样本未提供清单时，清单检查为 UNKNOWN，单段检查仍可执行。

## 工具与判断依据

| 检查 | 工具与规则 |
| --- | --- |
| 完整性 | Python 核对清单、字节数、SHA-256、文件可解析性及必需模态 |
| 视频 | FFprobe 探测时长和帧时间。时长偏差超过 0.1 秒与两个帧周期中的较大值时追加包时间检查。FFmpeg 严格解码并比对帧数 |
| 画面 | NumPy 分析 96 × 54 灰度帧。灰度不高于 16 的像素占比至少 98%，持续至少 0.5 秒判为黑屏。非黑帧平均绝对差不高于 0.15 且持续至少 1 秒提示复核 |
| 时序 | 检查时间重复、倒退、间隔偏离和模态覆盖。视频与传感器参考频率为 30 Hz 和 120 Hz。优先使用契约推荐匹配误差，默认 50 ms |
| 传感器 | 检查 CRC 状态、数值有效性、维度、手指掩码和有效标志。全部测量值完全相同且至少 50 条、持续至少 0.8 秒、相邻正间隔低于 30 ms 时提示复核 |

结果按 FAIL、UNKNOWN、WARN、PASS 的优先级汇总。单次媒体工具调用限时 45 秒，超时或临时系统错误重试一次，缺少工具直接标为 UNKNOWN。若无法获得有效图像则跳过依赖像素的检查，并继续独立传感器检查。

## 任务与输出

任务保存在 outputs/runs 下。每段完成后写入断点，重启后通过“恢复任务”继续。已完成样本可复用，未完成的样本从该段起点重新检查。输入指纹发生变化时应新建任务。

- report.html 支持逐项浏览、展开原始诊断并离线下载 PDF。
- report.json 保存结构化结论、定位、依据与建议。
- agent.jsonl 记录工具调用、执行时间、跳过原因和追查过程。
- task.json 保存任务状态和进度。

仅处理可信数据。报告和日志可能包含文件名、观测值及工具输出，共享前请自行复核。

## 验证与打包

~~~powershell
python -B src/test_agent.py -v
~~~

不依赖题包的测试可以直接运行。依赖本地题包或历史报告的测试在缺少对应输入时跳过。获授权的用户可将配套数据放在 assets/qc，完成一次六段检查后运行完整测试。执行 python -B src/generate.py --source "D:\Data\qc" 会在 assets 下另建验证副本，结果写入 outputs/verification。原始数据保持只读。

按需构建 Windows 桌面程序可安装 PyInstaller 6.2.0 并运行 src/build.ps1。构建脚本从 PATH 复制 FFmpeg 和 FFprobe，建议使用静态版本。构建结果位于 work/dist/AutoQC。重新分发时请核对第三方组件的许可和来源。

## 运行成本与局限

处理在本地 CPU 完成。内存主要用于逐帧灰度缓存和时间匹配矩阵。参考阈值需按设备校准，暗场可能触发黑屏，完全静止可能触发重复提示。后续优先改进分块解码、时间索引和跨模态冻结复核。
