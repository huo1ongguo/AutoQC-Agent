"""Display labels shared by the desktop, JSON and standalone HTML exports."""
NAMES = {
    "integrity":"文件一致性", "manifest":"清单核对", "contract":"数据契约",
    "missing":"必需文件缺失", "optional":"可选文件缺失", "parse":"文件解析",
    "index":"帧编号连续性", "frame_table":"视频与帧表一致性", "frame_count":"解码帧数核对",
    "decode":"视频解码异常", "frames":"有效画面", "black":"黑屏",
    "repeat":"疑似重复帧", "single_frame":"单帧异常", "duration":"视频时长",
    "pixel_checks":"画面质量检查", "time":"时间点数量", "pts":"帧时间完整性",
    "drift":"帧时间偏差", "duplicate":"时间戳重复", "reverse":"时间戳倒退",
    "gap":"时间间隔异常", "rate":"采样频率", "unmatched":"帧时间未匹配",
    "coverage":"跨模态时间覆盖", "finger":"手指有效性", "sensor":"传感器数据解析",
    "crc":"传输校验", "value":"传感器数值异常", "sensor_hold":"传感器疑似冻结",
    "execution":"检查执行异常", "blocked":"前置条件不足", "tool":"工具不可用"
}

def explain(code,raw):
    lower=raw.lower()
    if code=="decode":
        if "nal unit" in lower:
            return "视频编码数据块异常，无法正常还原画面"
        if "moov atom" in lower:
            return "视频缺少必要的索引信息，无法读取"
        if "invalid data" in lower:
            return "视频数据格式无法识别"
        if "decoder" in lower and "not found" in lower:
            return "缺少对应的视频解码器"
        return "读取或解码视频时发生错误，请查看原始日志"
    if "timed out" in lower or "timeoutexpired" in lower:
        return "检查工具运行超时，未取得结果"
    if "winerror 2]" in lower or "no such file" in lower:
        return "找不到所需文件或检查工具"
    if "permission" in lower or "winerror 5]" in lower:
        return "访问被拒绝，请核对文件权限"
    return {"tool":"检查工具无法正常运行","execution":"检查未能完成",
            "parse":"无法按契约解析文件","manifest":"无法核对清单",
            "contract":"数据契约无法读取或格式不受支持",
            "integrity":"文件读取或校验时发生错误"}.get(code,"检查出现异常")

def describe(report):
    for sample in report["results"]:
        checks=sample["checks"]
        zero=any(x["code"]=="decode" and x["observed"] in ("0 帧","成功解码 0 帧，无法检查画面") for x in checks)
        for x in checks:
            code=x["code"]
            x["rule_name"]=NAMES.get(code,"其他检查")
            if "raw_log" in x:
                continue
            raw=x["observed"]
            if code=="decode" and raw in ("0 帧","成功解码 0 帧，无法检查画面"):
                x["observed"]="成功解码 0 帧，无法检查画面"
            elif code in ("decode","tool","execution") or (
                    code in ("parse","contract","manifest","integrity") and
                    x["status"]!="PASS" and not any("\u4e00"<=c<="\u9fff" for c in raw)):
                x["raw_log"]=raw
                summary=explain(code,raw)
                if code=="decode" and zero:
                    stage={"ffprobe":"探测","ffmpeg":"解码"}.get(x.get("source_tool"),"视频")
                    summary=stage+"异常 · "+summary+"，成功解码 0 帧"
                x["observed"]=summary
    return report
