#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CMIS Daily report generator.

本脚本只负责生成 GitHub Pages 静态产物，不生成或依赖 GitHub Actions。
核心修正：
- 国内租赁主口径固定为“万元/8卡整机/月”，不再把国内价格作为“元/卡/小时”反复折算。
- 普通样本只有 Validate == PASS 且 Confidence >= 70 才进入主图、主指标、利润测算和 AI 总结。
- 国产战略关注卡即使置信度不足，也进入国内指数表展示，但标注为战略关注/待复核，不进入 ROI 或方向性结论。
- REVIEW / REJECT 数据进入审计摘要与异常样本；战略关注样本同时进入国内指数表。
- 不再回写 README，避免覆盖仓库说明文档。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

# 导入价格变动追踪模块
sys.path.insert(0, str(Path(__file__).resolve().parent))
import change_log
import cmis_index

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("CMIS_OUT", ROOT))
TZ = timezone(timedelta(hours=8))
NOW = datetime.now(TZ)
DATE = NOW.date().isoformat()
FREEZE_TIME = NOW.replace(second=0, microsecond=0).isoformat()
FREEZE_LABEL = NOW.strftime("%Y-%m-%d %H:%M")
STAMP = NOW.strftime("%Y-%m-%d %H:%M:%S UTC+08:00")
ASSET_VERSION = NOW.strftime("%Y%m%d%H%M%S")
FX_USD_CNY = 7.20
FX_SOURCE = "fallback (默认值)"
FX_FETCHED_AT = None
REPORT_VERSION = "v1.6.0"


def _fetch_fx_from_api(url: str, rate_path: list[str], timeout: int = 10) -> float | None:
    """从指定 API 获取 USD/CNY 汇率，失败返回 None。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CMIS-Daily/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        rate = data
        for key in rate_path:
            if isinstance(rate, dict):
                rate = rate.get(key)
            else:
                return None
        if rate and isinstance(rate, (int, float)) and 6.0 < rate < 8.0:
            return round(float(rate), 4)
    except Exception:
        pass
    return None


def _fetch_live_fx() -> tuple[float | None, str]:
    """多源获取 USD/CNY 汇率，返回 (rate, source)。
    
    优先级：
    1. Frankfurter API（欧洲央行参考汇率）
    2. open.er-api.com（免费汇率API）
    3. 失败返回 (None, "all failed")
    """
    # 源1: Frankfurter / ECB
    rate = _fetch_fx_from_api(
        "https://api.frankfurter.app/latest?from=USD&to=CNY",
        ["rates", "CNY"],
        timeout=15,
    )
    if rate:
        return rate, "Frankfurter (ECB reference rate)"
    
    # 源2: open.er-api.com
    rate = _fetch_fx_from_api(
        "https://open.er-api.com/v6/latest/USD",
        ["rates", "CNY"],
        timeout=10,
    )
    if rate:
        return rate, "open.er-api.com"
    
    return None, "all API failed"


_LIVE_FX, _LIVE_FX_SOURCE = _fetch_live_fx()
if _LIVE_FX:
    FX_USD_CNY = _LIVE_FX
    FX_SOURCE = _LIVE_FX_SOURCE
    FX_FETCHED_AT = FREEZE_TIME


def git_commit() -> str:
    """获取整个仓库的最新 commit 哈希。"""
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def git_prompt_commit() -> str:
    """获取 prompts/ 目录的最新 commit 哈希，用于追踪 Prompt 版本稳定性。"""
    try:
        prompts_dir = ROOT / "prompts"
        if not prompts_dir.exists():
            return "unknown"
        return subprocess.check_output(
            ["git", "log", "-1", "--format=%h", "--", "prompts/"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


PROMPT_VERSION = git_prompt_commit()

SOURCES = [
    {
        "id": 1,
        "tier": "主口径/行业",
        "title": "SMM 算力快讯：H100/A100/RTX 5090 月租报价",
        "url": "https://news.metal.com/featured-category.html/newscontent/103972175-smm-computing-power-flash-an-intelligent-computing-company-quoted-monthly-rental-prices-for-multiple-gpu-models-includin",
        "note": "国内租赁主口径，仅在对象、单位和合理性校验通过后进入指数。",
    },
    {
        "id": 2,
        "tier": "主口径/行业",
        "title": "ComputeStacker GPU cloud pricing guide",
        "url": "https://computestacker.com/insights/gpu-cloud-pricing-guide-2026/",
        "note": "海外 GPU Cloud 小时价参考，不进入国内租赁指数。",
    },
    {
        "id": 3,
        "tier": "官方/校验",
        "title": "Lambda GPU cloud pricing",
        "url": "https://lambda.ai/pricing",
        "note": "海外公开云价辅助校验。",
    },
    {
        "id": 4,
        "tier": "官方",
        "title": "OpenAI API Pricing",
        "url": "https://openai.com/api/pricing/",
        "note": "Token Official Price 来源之一。",
    },
    {
        "id": 5,
        "tier": "官方",
        "title": "DeepSeek API Pricing",
        "url": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing",
        "note": "Token Official Price 来源之一。",
    },
    {
        "id": 6,
        "tier": "官方",
        "title": "阿里云百炼模型价格",
        "url": "https://help.aliyun.com/zh/model-studio/model-pricing",
        "note": "Token Official Price 来源之一。",
    },
    {
        "id": 7,
        "tier": "海外云价",
        "title": "RunPod GPU Cloud Pricing",
        "url": "https://www.runpod.io/pricing",
        "note": "可抓取 B300、B200、H200、H100、A100、L40S、RTX 5090、L4 等 GPU 小时价。",
    },
    {
        "id": 8,
        "tier": "海外云价",
        "title": "Lambda AI Cloud Pricing",
        "url": "https://lambda.ai/pricing",
        "note": "可抓取 B200、H100、A100 以及 1-Click Cluster 的 B200/H100 多 GPU 价格。",
    },
    {
        "id": 9,
        "tier": "海外云价/Marketplace",
        "title": "Vast.ai GPU Pricing",
        "url": "https://vast.ai/pricing",
        "note": "可抓取 p25、median、p90 等 Marketplace 实时价格分布，用于 Source Consensus。",
    },
    {
        "id": 10,
        "tier": "采购/整机辅助",
        "title": "BIZON ZX9000 GPU Server",
        "url": "https://bizon-tech.com/bizon-zx9000.html",
        "note": "可抓取 2 卡工作站/服务器配置价，用于采购辅助，不直接进入 8 卡 HGX 主口径。",
    },
    {
        "id": 11,
        "tier": "官方规格",
        "title": "NVIDIA H200 GPU",
        "url": "https://www.nvidia.com/en-us/data-center/h200/",
        "note": "用于确认 H200 SXM/NVL 规格、显存、服务器形态，不提供采购成交价。",
    },
    {
        "id": 12,
        "tier": "采购/招投标",
        "title": "中国政府采购网",
        "url": "http://www.ccgp.gov.cn/",
        "note": "用于检索 8卡 AI 训练/推理服务器中标公告和采购价。",
    },
    {
        "id": 13,
        "tier": "海外云价/聚合源",
        "title": "Cloud-GPUs.com",
        "url": "https://cloud-gpus.com/",
        "note": "覆盖 30+ providers、75+ GPU models、5000+ instance configurations，适合补齐海外 GPU Cloud 覆盖率和中位价。",
    },
    {
        "id": 14,
        "tier": "海外云价/聚合源",
        "title": "GPUCloudPricing",
        "url": "https://www.gpucloudpricing.com/",
        "note": "提供 GPU 云厂商特性和价格横向对比，适合作为 RunPod、Vast.ai、Novita、Salad 等平台的辅助参考。",
    },
    {
        "id": 15,
        "tier": "Token 市场价/性价比",
        "title": "llmpricing",
        "url": "https://sanand0.github.io/llmpricing/",
        "note": "提供 LLM 输入价格与 LMSYS/LMArena Elo 的性价比视图，适合做 Token 市场参考，不替代官方价。",
    },
    {
        "id": 16,
        "tier": "Token 市场价/辅助矩阵",
        "title": "morph-llm LLM Cost Calculator",
        "url": "https://www.morphllm.com/llm-cost-calculator",
        "note": "可作为模型价格、上下文窗口和限流信息的辅助源，需标注为 Market / Reference。",
    },
    {
        "id": 17,
        "tier": "Token 结构化/开源",
        "title": "LiteLLM model_prices_and_context_window.json",
        "url": "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json",
        "note": "机器可读模型价格、上下文窗口和 provider 映射源；只作 Market / Structured Auxiliary，不替代官方价。",
    },
    {
        "id": 18,
        "tier": "Token 市场价/API",
        "title": "OpenRouter Models API",
        "url": "https://openrouter.ai/api/v1/models",
        "note": "机器可读模型、上下文和市场路由价格源；官方价缺失时只能标注为市场价。",
    },
    {
        "id": 19,
        "tier": "Token 结构化/目录",
        "title": "models.dev API",
        "url": "https://models.dev/api.json",
        "note": "多 provider 模型目录和价格结构化源，用于发现缺失模型和交叉校验。",
    },
    {
        "id": 20,
        "tier": "Token 结构化/辅助",
        "title": "BenchLM pricing JSON",
        "url": "https://www.benchlm.ai/data/pricing.json",
        "note": "模型价格矩阵辅助源，用于补充 Token 市场价和冲突审计。",
    },
    {
        "id": 21,
        "tier": "Token 性能/市场辅助",
        "title": "Artificial Analysis",
        "url": "https://artificialanalysis.ai/",
        "note": "可提供模型价格、速度、质量、上下文等市场对比信息；不替代官方价格页。",
    },
    {
        "id": 22,
        "tier": "海外云价/API",
        "title": "TensorDock Hostnodes API",
        "url": "https://dashboard.tensordock.com/api/docs/fetch-hostnodes",
        "note": "可抓取节点级 GPU price_per_hr、availableCount、vCPU/RAM/storage 单价，用于海外 GPU Cloud 辅助样本。",
    },
    {
        "id": 23,
        "tier": "海外云价",
        "title": "DataCrunch Pricing",
        "url": "https://datacrunch.io/pricing",
        "note": "可抓取海外 GPU 实例价、GPU 数和区域，用于 GPU_CLOUD 标准化。",
    },
    {
        "id": 24,
        "tier": "海外云价/Marketplace",
        "title": "CUDO Compute Pricing",
        "url": "https://www.cudocompute.com/pricing",
        "note": "GPU Marketplace 价格和可用性辅助源，进入海外 GPU Cloud 模块。",
    },
    {
        "id": 25,
        "tier": "海外云价/企业云",
        "title": "CoreWeave GPU Cloud",
        "url": "https://www.coreweave.com/products/gpu-cloud",
        "note": "企业 GPU 云产品源；公开价缺失时记录为 Price Missing，不推断。",
    },
    {
        "id": 26,
        "tier": "海外云价/官方",
        "title": "Nebius AI Cloud Prices",
        "url": "https://nebius.com/prices",
        "note": "海外 GPU 云实例价、区域和 GPU 数来源，用于 GPU_CLOUD 辅助校验。",
    },
    {
        "id": 27,
        "tier": "海外云价/官方",
        "title": "Oracle Cloud Infrastructure Price List",
        "url": "https://www.oracle.com/cloud/price-list/",
        "note": "OCI GPU 实例公开价；必须解析实例 GPU 数后再标准化。",
    },
    {
        "id": 28,
        "tier": "海外云价/Serverless",
        "title": "Modal Pricing",
        "url": "https://modal.com/pricing",
        "note": "Serverless GPU 价格源；按 GPU 秒/小时归类为海外辅助，不进入国内租赁指数。",
    },
    {
        "id": 29,
        "tier": "国内云价/辅助",
        "title": "阿里云 GPU 云服务器价格",
        "url": "https://www.aliyun.com/price/product?productCode=ecs",
        "note": "国内云厂商实例价，只进入 Auxiliary Quotes，不进入国内 8卡整机主指数。",
    },
    {
        "id": 30,
        "tier": "国内云价/辅助",
        "title": "腾讯云 GPU 云服务器",
        "url": "https://cloud.tencent.com/product/gpu",
        "note": "国内 GPU 云实例辅助源；包月、按量和竞价需分列。",
    },
    {
        "id": 31,
        "tier": "国内云价/辅助",
        "title": "华为云 GPU 加速型云服务器",
        "url": "https://www.huaweicloud.com/product/gpu.html",
        "note": "国内 GPU 云实例辅助源；不得直接进入国内租赁主口径。",
    },
    {
        "id": 32,
        "tier": "国内云价/辅助",
        "title": "AutoDL 价格",
        "url": "https://www.autodl.com/price",
        "note": "国内 GPU 租赁平台单卡/容器价，进入辅助样本和覆盖率诊断。",
    },
    {
        "id": 33,
        "tier": "国内云价/辅助",
        "title": "矩池云主机市场",
        "url": "https://matpool.com/host-market",
        "note": "国内 GPU 租赁平台市场价，作为辅助线索和候选样本。",
    },
    {
        "id": 34,
        "tier": "采购/招投标",
        "title": "高校采购与公共资源交易中心",
        "url": "https://www.ccgp.gov.cn/cggg/dfgg/",
        "note": "检索高校、科研院所和地方公共资源 AI 服务器中标公告，进入采购价或候选样本。",
    },
    {
        "id": 35,
        "tier": "官方规格/OEM",
        "title": "NVIDIA Data Center GPUs",
        "url": "https://www.nvidia.com/en-us/data-center/",
        "note": "用于 GPU 型号、显存、系统形态和生命周期校验，不提供成交价。",
    },
    {
        "id": 36,
        "tier": "整机规格/OEM",
        "title": "Supermicro GPU Systems",
        "url": "https://www.supermicro.com/en/products/gpu",
        "note": "用于确认 4卡/8卡/多卡服务器形态，价格需另行验证。",
    },
    {
        "id": 37,
        "tier": "采购/整机辅助",
        "title": "Exxact GPU Systems",
        "url": "https://www.exxactcorp.com/",
        "note": "整机配置价辅助源；需区分工作站、服务器、GPU 数和税费。",
    },
    {
        "id": 38,
        "tier": "采购/整机辅助",
        "title": "Thinkmate GPU Servers",
        "url": "https://www.thinkmate.com/",
        "note": "GPU 服务器配置价辅助源；单一渠道最多进入 Auxiliary 或 Candidate。",
    },
    {
        "id": 39,
        "tier": "国内租赁/SMM 深扒",
        "title": "SMM 算力金属直播",
        "url": "https://news.smm.cn/live/metal/143",
        "note": "国内服务器租赁价格深扒主入口，需按近 7 日快讯抽取 H100/H200/H20/A100/4090/5090/昇腾等价格和供需信号。",
    },
    {
        "id": 40,
        "tier": "国内租赁/SMM 移动页",
        "title": "SMM 移动详情页：H100/A100/5090 月租",
        "url": "https://m.smm.cn/news/detail/103972174",
        "note": "SMM 原文移动页，用于校验 H100 7.6 万、A100 40G 1.3 万、八卡 5090 1.2 万/月等原始样本。",
    },
    {
        "id": 41,
        "tier": "国内租赁/SMM 镜像",
        "title": "SMM news.metal.com 镜像：H100/A100/5090 月租",
        "url": "https://news.metal.com/about-us.html/newscontent/103972175-smm-computing-power-flash-an-intelligent-computing-company-quoted-monthly-rental-prices-for-multiple-gpu-models-includin",
        "note": "SMM 多语言镜像，用于补全文本和跨页面校验，不作为独立来源重复计数。",
    },
    {
        "id": 42,
        "tier": "国内租赁/门户线索",
        "title": "GoGPU / 捷智算 H100 租赁线索",
        "url": "https://gogpu.cn/news/detail/596.html",
        "note": "国内 H100 服务器租赁价格线索，仅进入 Candidate / Lead，需与 SMM/IDC/运营商交叉验证。",
    },
    {
        "id": 43,
        "tier": "国内租赁/门户线索",
        "title": "墨天轮 H100 租用榜单",
        "url": "https://www.modb.pro/db/2068888499013640192",
        "note": "H100 租赁榜单和平台特性线索，低置信辅助，不进入主指数。",
    },
    {
        "id": 44,
        "tier": "国内租赁/个人站线索",
        "title": "OmniYQ GPU 算力租赁平台",
        "url": "https://www.omniyq.com/",
        "note": "国内外裸金属八卡机报价线索，作为 Candidate / Lead 保存，需逐条复核。",
    },
    {
        "id": 45,
        "tier": "国内租赁/自媒体线索",
        "title": "东方财富财富号 GPU 租金走势线索",
        "url": "https://caifuhao.eastmoney.com/news/1739405719",
        "note": "自媒体价格走势线索，仅用于发现缺口和候选样本，不进入主指数或 AI 总结。",
    },
    {
        "id": 46,
        "tier": "Token 官方/国产",
        "title": "腾讯混元生文计费概述",
        "url": "https://cloud.tencent.com/document/product/1729/97731",
        "note": "腾讯混元官方 Token 计费来源，需抓取 Hunyuan-a13b、Hunyuan-role-latest 等模型。",
    },
    {
        "id": 47,
        "tier": "Token 官方/国产",
        "title": "火山方舟模型服务价格",
        "url": "https://www.volcengine.com/docs/82379/1099320",
        "note": "豆包、火山方舟和部分托管模型官方价格来源，需按输入长度区间分列。",
    },
    {
        "id": 48,
        "tier": "Token 官方/国产",
        "title": "Kimi / Moonshot 模型推理定价",
        "url": "https://platform.kimi.com/docs/pricing/chat",
        "note": "Kimi K2.7 Code、Kimi K2.6、Moonshot V1 等官方价格来源。",
    },
    {
        "id": 49,
        "tier": "Token 官方/国产",
        "title": "智谱开放平台计费",
        "url": "https://open.bigmodel.cn/pricing",
        "note": "已确认 GLM-5.2 输入 8、输出 28、缓存命中 2 元/百万 tokens。",
    },
    {
        "id": 50,
        "tier": "Token 官方/国产",
        "title": "百度千帆模型计费",
        "url": "https://cloud.baidu.com/doc/qianfan/s/wmh4sv6ya",
        "note": "已确认 ERNIE-4.5-Turbo-VL-32K 3/9 元/百万 tokens，并继续记录 ERNIE 5.0 分档价。",
    },
    {
        "id": 51,
        "tier": "Token 官方/国产",
        "title": "MiniMax Pay-as-you-go Pricing",
        "url": "https://platform.minimaxi.com/docs/guides/pricing-paygo",
        "note": "已确认 MiniMax-M3 标准层与优先服务倍率价格。",
    },
    {
        "id": 52,
        "tier": "Token 境内三方",
        "title": "硅基流动模型价格",
        "url": "https://siliconflow.cn/pricing",
        "note": "境内三方模型价格基准，仅精确匹配模型写入精确价，近似匹配需标注。",
    },
    {
        "id": 53,
        "tier": "国产云价/官方",
        "title": "天翼云 GPU 云主机价格总览",
        "url": "https://www.ctyun.cn/document/10029787/10047957",
        "note": "用于寒武纪 PCH1 云实例价格与 1-3 年 8.5 折政策，云价折算不得伪装成整机长租成交价。",
    },
    {
        "id": 54,
        "tier": "国产云价/官方",
        "title": "天翼云寒武纪计算加速型云主机规格",
        "url": "https://www.ctyun.cn/document/10029787/10349603",
        "note": "用于确认 PCH1 最大公开规格为 4×MLU370-S4，折算到 8卡云实例等效价。",
    },
    {
        "id": 55,
        "tier": "国产整机/配置",
        "title": "金品 KG4208-H73 海光双路 8卡 GPU 服务器",
        "url": "https://www.scsi.cn/newsarc/id/586.html",
        "note": "用于确认海光平台 4U 双路 8卡国产化 GPU 服务器配置；未提供公开租赁价格。",
    },
    {
        "id": 56,
        "tier": "国产租赁/供给线索",
        "title": "UCache 摩尔线程 S4000 8卡训推一体机租赁",
        "url": "https://ucache.cn/enterprise/new/302.html",
        "note": "用于确认摩尔线程 MTT S4000 8卡训推一体机可租赁；未提供公开月租价格。",
    },
    {
        "id": 57,
        "tier": "国产规格/官方",
        "title": "摩尔线程 MTT S4000 官方规格",
        "url": "https://www.mthreads.com/product/S4000",
        "note": "用于确认 MTT S4000 支持单机 8卡和多机多卡训练策略。",
    },
    {
        "id": 58,
        "tier": "国产规格/媒体转发",
        "title": "壁仞 BR100 / BR104 技术与 8卡 OAM 服务器形态",
        "url": "https://ex.chinadaily.com.cn/exchange/partners/82/rss/channel/cn/columns/snl9a7/stories/WS62fb45eca3101c3ee7ae3ff6.html",
        "note": "用于确认壁仞 BR100/BR104、OAM/PCIe 板卡、8个 OAM 模组 UBB 全互联、海玄 OAM 服务器 8PFLOPS / 512GB HBM2e / 7kW 等规格线索；不提供租赁成交价。",
    },
    {
        "id": 59,
        "tier": "国产规格/平台文档",
        "title": "Gitee AI 摩尔线程 MTT S5000 集群文档",
        "url": "https://ai.gitee.com/docs/compute/clusters_gpu/moore_gpu",
        "note": "用于确认 MTT S5000 面向大模型训练推理、80GB 显存、Dense 1000 TFlops、MTLink 8卡全连接拓扑和 784GB/s 卡间互联；不提供租赁成交价。",
    },
    {
        "id": 60,
        "tier": "行业研报/租赁模型",
        "title": "天风证券：国内算力需求方兴未艾，重视算力租赁及 AI 基建投资机遇",
        "url": "https://pdf.dfcfw.com/pdf/H3_AP202504111654883638_1.pdf",
        "note": "用于校验算力租赁按“每台服务器（含8张GPU）/台/月”计租的行业模型，并以 8卡 H100 设备五年租期月租 7万元作为租赁核价锚点之一。",
    },
    {
        "id": 61,
        "tier": "采购/招投标",
        "title": "郑州大学第一附属医院 8卡 GPU 服务器项目",
        "url": "http://hnsggzyjy.henan.gov.cn/jyxx/002002/002002003/20260310/e8d630b0-3bb4-4760-875c-6742753deb55.html",
        "note": "公开资源交易结果显示 8卡 GPU 服务器项目成交单价 149 万元，用于国产/通用 8卡服务器采购价低端锚点；需结合具体 GPU 型号使用。",
    },
    {
        "id": 62,
        "tier": "采购/招投标",
        "title": "中国海洋大学八卡 GPU 服务器采购项目中标公告",
        "url": "http://www.ccgp.gov.cn/cggg/zygg/zbgg/202501/t20250115_24069441.htm",
        "note": "中标金额 119 万元，用于 8卡 GPU 服务器采购价低端样本；需解析具体 GPU 型号后才可提高置信度。",
    },
    {
        "id": 63,
        "tier": "采购/渠道报价",
        "title": "超聚变 8U AI 8卡 H20 GPU 服务器渠道价",
        "url": "https://pingjia.taobao.com/dHpXeXM5NmFwbjFqTklUZStWZ291Zz09.html",
        "note": "公开渠道页显示 8卡 H20 96G/141G 服务器约 109 万元，用于 H20 采购价候选；电商渠道需降级为 Candidate。",
    },
    {
        "id": 64,
        "tier": "采购/渠道报价",
        "title": "ZOL RTX 4090 8卡 AI 服务器报价",
        "url": "https://detail.zol.com.cn/server/index2121071.shtml",
        "note": "公开渠道页显示 RTX 4090 8卡服务器参考报价约 26 万元，用于消费级 8卡整机采购价锚点。",
    },
    {
        "id": 65,
        "tier": "采购/渠道报价",
        "title": "1688 4090/5090 8卡 GPU 服务器报价",
        "url": "http://m.1688.com/offer/919018240266.html",
        "note": "公开渠道页显示 4090/5090 8卡一体机约 37-37.94 万元，用于消费级采购价上沿候选。",
    },
    {
        "id": 66,
        "tier": "采购/框架协议线索",
        "title": "农业发展银行国产 GPU 服务器框架协议线索",
        "url": "https://xueqiu.com/7686006657/337516792",
        "note": "公开转述显示昇腾 910B 推理服务器 154.5 万元/台、训练服务器 212.2 万元/台、配件约 9.7 万元；用于 910B/910C 采购价候选，需继续追溯原始公告。",
    },
    {
        "id": 67,
        "tier": "采购/国产卡渠道",
        "title": "海光 K100 GPU 卡采购价格线索",
        "url": "https://jsj.nwpu.edu.cn/info/1599/25675.htm",
        "note": "高校采购结果显示海光 K100 64GB GPU 卡单价 4.6 万元；另有公开渠道显示 8.4 万元/张，整机采购价需加服务器、网络、维保和集成费用。",
    },
    {
        "id": 68,
        "tier": "采购/国产卡渠道",
        "title": "摩尔线程 MTT S4000 显卡报价",
        "url": "http://detail.xa.zol.com.cn/detail/2161613/price/",
        "note": "ZOL 公开报价显示 MTT S4000 参考价约 8.64 万元/张；需加服务器底座、网络、电源、维保形成 8卡整机采购价。",
    },
    {
        "id": 69,
        "tier": "采购/国产卡渠道",
        "title": "摩尔线程 MTT S4000 公开渠道价线索",
        "url": "https://mobile-phone.taobao.com/chanpin/1ca179511e98d3df4d1359ff998a7792.html",
        "note": "公开渠道页显示 MTT S4000 48GB 算力卡约 5.9-7.0 万元/张，用于摩尔线程 MTT S4000 8卡整机采购价区间低端锚点。",
    },
    {
        "id": 70,
        "tier": "国产租赁/平台",
        "title": "极智算 jygpu.com：910B 裸金属租赁",
        "url": "https://www.jygpu.com/",
        "note": "已验证有 910B 裸金属（15,600-17,040元/月）和 NVIDIA 系列；尚未验证摩尔线程/壁仞/寒武纪/海光覆盖。",
    },
    {
        "id": 71,
        "tier": "国产租赁/平台",
        "title": "云擎天下 omniyq.com：GPU 算力批量租赁",
        "url": "https://www.omniyq.com/",
        "note": "已验证有 910B 裸金属（15,000元/月）和 NVIDIA 系列；尚未验证摩尔线程/壁仞/寒武纪/海光覆盖。",
    },
    {
        "id": 72,
        "tier": "国产云价/单卡",
        "title": "胜算云 shengsuanyun.com：国产 GPU 单卡云实例",
        "url": "https://www.shengsuanyun.com/hashrate",
        "note": "已验证有壁仞天垓100（1.49元/时）、摩尔线程S4000（1.69元/时）、昇腾910（2.36元/时）单卡云实例价；无8卡整机月租价。",
    },
    {
        "id": 73,
        "tier": "国产云价/单卡",
        "title": "模力方舟 ai.gitee.com/compute：Gitee AI 算力市场",
        "url": "https://ai.gitee.com/compute",
        "note": "已验证有海光BW1000（8卡整机3.00元/时）、摩尔线程S5000（8卡整机8.00元/时）、壁仞天垓150（8卡整机2.50元/时）、壁砺106M（8卡整机2.00元/时）、天数智芯智铠100（8卡整机1.50元/时）、燧原S60（8卡整机2.00元/时）、昇腾910B系列（8-16卡整机4.00-6.00元/时）云实例价（均为整机价，2026-09-28 口径修正）；无8卡整机月租价。",
    },
    {
        "id": 74,
        "tier": "国产租赁/平台",
        "title": "智星云 ai-galaxy.cn：GPU 算力服务平台",
        "url": "https://www.ai-galaxy.cn/",
        "note": "有昇腾910B、海光DCU、壁仞天垓100现货，但公开页面无价格；裸金属/云主机需登录查看。",
    },
    {
        "id": 75,
        "tier": "国产租赁/门户线索",
        "title": "什么值得买：区域 GPU 租用调研",
        "url": "https://post.m.smzdm.com/",
        "note": "厦门地区调研显示寒武纪思元590单卡7,000-8,000元/月、昇腾910B单卡8,500-9,500元/月；非8卡整机价，仅作区域市场线索。",
    },
]

def _load_discovered_gpu() -> list[tuple[str, list[str]]] | None:
    """尝试加载动态发现的 GPU 列表；失败或不存在时返回 None，回退到硬编码。"""
    path = ROOT / "data" / f"discovered_gpu_{DATE}.json"
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        baseline = data.get("baseline_groups")
        if baseline and isinstance(baseline, list):
            return [(group[0], group[1]) for group in baseline]
    except Exception as e:
        print(f"[warn] failed to load discovered GPU: {e}")
    return None


_GPU_GROUPS_FALLBACK = [
    ("Training", ["GB300", "GB200", "B300", "B200", "H200", "H100 80G", "H800", "A100 80G", "A800"]),
    ("Inference", ["L40S", "L20", "L4"]),
    ("Consumer", ["RTX 5090", "RTX 4090"]),
    ("国产", ["昇腾 910C", "昇腾 910B", "昇腾 950PR", "寒武纪 MLU370-X8", "寒武纪 MLU590", "海光 DCU K100", "海光 DCU Z100", "壁仞 BR100", "摩尔线程 MTT S4000", "摩尔线程 MTT S5000"]),
]

GPU_GROUPS = _load_discovered_gpu() or _GPU_GROUPS_FALLBACK
GPU_ORDER = [gpu for _, items in GPU_GROUPS for gpu in items]
GPU_CLASS = {gpu: group for group, items in GPU_GROUPS for gpu in items}
STRATEGIC_DOMESTIC_GPUS = {"昇腾 910B", "昇腾 950PR", "寒武纪 MLU370-X8", "寒武纪 MLU590", "海光 DCU K100", "海光 DCU Z100", "壁仞 BR100", "摩尔线程 MTT S4000", "摩尔线程 MTT S5000"}


def _load_discovered_gpu_prices() -> tuple[dict[str, dict], dict[str, dict]]:
    """加载动态发现的 GPU 价格锚点；失败时返回空字典，回退到硬编码。"""
    path = ROOT / "data" / f"discovered_gpu_{DATE}.json"
    domestic: dict[str, dict] = {}
    overseas: dict[str, tuple] = {}
    try:
        if not path.exists():
            return domestic, overseas
        data = json.loads(path.read_text(encoding="utf-8"))
        d_anchors = data.get("domestic_price_anchors", {})
        o_anchors = data.get("overseas_price_anchors", {})

        # 海外名称映射：基线名称 -> 锚点名称
        o_name_map = {
            "H100 80G": "H100 SXM",
            "A100 80G": "A100 80G SXM",
        }

        # 处理国内锚点 -> DOMESTIC_RENTAL_INPUT 格式
        for gpu, info in d_anchors.items():
            if info.get("status") in ("DISCONTINUED", "SKIP"):
                continue
            monthly = info.get("monthly_wan")
            source = info.get("monthly_source") or info.get("note", "动态采集")[:40]
            note = info.get("note", "")
            # 优先使用动态数据自带的 _price_basis，否则按来源推断
            dynamic_basis = info.get("_price_basis")
            if dynamic_basis:
                price_basis = dynamic_basis
            elif info.get("status") == "NEW_RELEASE":
                price_basis = None  # 新发布无公开价
            elif "折算" in source or "折算" in note or "小时价反推" in source:
                price_basis = "云价折算"
            elif "SMM区间中点" in source or "低置信" in note:
                price_basis = "低置信观察"
            elif "市场核价" in source or "市场核价" in note or "估算" in source:
                continue  # 已废弃的市场核价数据，跳过不加载，回退到硬编码
            else:
                price_basis = "公开成交/主口径价"
            # 若没给月租但有小时价，反推月租（单卡小时 -> 8卡整机月 × 0.7长协折扣）
            if monthly is None:
                hourly = info.get("tencent_hourly") or info.get("aliyun_hourly") or info.get("volcano_hourly") or info.get("tianyi_hourly")
                if hourly is not None:
                    monthly = round(hourly * 8 * 24 * 30 * 0.7 / 10000, 2)
                    source = f"{source} 小时价×0.7折算"
                    price_basis = "云价折算"
            if monthly is not None:
                conf = 85 if "SMM" in note or "样本" in note else 75
                # 2026-11-22 修正：云价折算仅作占位展示，永远不得标 PASS 进主指数。
                # 若硬编码已有云价折算 REVIEW 占位（国产战略关注卡），优先保留硬编码，
                # 动态云价折算仅降为 aux 参考字段（避免模力方舟整机等动态云价覆盖既有占位）。
                if price_basis == "云价折算":
                    _hard = DOMESTIC_RENTAL_INPUT.get(gpu)
                    if _hard and "云价折算" in str(_hard.get("price_basis", "")):
                        continue  # 硬编码已是云价折算占位，跳过动态覆盖
                entry: dict[str, Any] = {
                    "original": note or f"动态采集 {gpu}",
                    "monthly_wan": monthly,
                    "price_basis": price_basis,
                    "source": source,
                    "confidence": conf,
                    "consensus": "Medium",
                    "historical": "HIST_INSUFFICIENT",
                    "status": "REVIEW" if price_basis == "云价折算" else "PASS",
                    "note": note,
                }
                # 保留动态采集中的折算参考值
                if "price_band_aux" in info:
                    entry["price_band_aux"] = info["price_band_aux"]
                domestic[gpu] = entry

        # 处理海外锚点 -> dict 格式 (usd, conf, consensus, note, source)
        for gpu_base, anchor_name in o_name_map.items():
            if anchor_name in o_anchors:
                o_anchors[gpu_base] = o_anchors.pop(anchor_name)
        for gpu, info in o_anchors.items():
            prices = []
            src_labels = []
            for k in ("runpod", "lambda", "cloudgpus", "vast_median"):
                v = info.get(k)
                if v is not None:
                    prices.append(v)
                    src_labels.append(k)
            # 开源数据集价格（gpu-rental-prices）
            open_ds = info.get("open_dataset")
            if open_ds is not None:
                prices.append(open_ds)
                src_labels.append("gpu-rental-prices")
            if not prices:
                continue
            usd = round(sum(prices) / len(prices), 2)
            src_cnt = len(prices)
            conf = 90 if src_cnt >= 3 else (85 if src_cnt == 2 else 80)
            consensus = "High" if src_cnt >= 3 else ("Medium" if src_cnt == 2 else "Low")
            note = f"动态采集 {gpu}：{'/'.join(src_labels)} 均价"
            source = f"海外动态采集：{'/'.join(src_labels)}"
            overseas[gpu] = {"usd": usd, "conf": conf, "consensus": consensus, "note": note, "source": source}

    except Exception as e:
        print(f"[warn] failed to load discovered GPU prices: {e}")
    return domestic, overseas


def cny_from_usd(v: float | None) -> float | None:
    return None if v is None else round(v * FX_USD_CNY, 2)


def usd_from_cny(v: float | None) -> float | None:
    return None if v is None else round(v / FX_USD_CNY, 4)


def fmt(v, suffix: str = "") -> str:
    if v is None:
        return "暂不可得"
    if isinstance(v, float):
        if abs(v) >= 10000:
            return f"{v:,.0f}{suffix}"
        return f"{v:,.2f}{suffix}".rstrip("0").rstrip(".")
    if isinstance(v, int):
        return f"{v:,}{suffix}"
    return f"{v}{suffix}"


def pass_status(row: dict) -> bool:
    return row.get("校验状态") == "PASS" and (row.get("Confidence Score") or 0) >= 70


def domestic_index_status(row: dict) -> bool:
    return pass_status(row) or row.get("GPU 型号") in STRATEGIC_DOMESTIC_GPUS


def monthly_wan_to_hourly_cny(monthly_wan: float | None) -> float | None:
    if monthly_wan is None:
        return None
    return round(monthly_wan * 10000 / 8 / 24 / 30, 2)


def infer_match_level(source: str) -> str:
    text = source or ""
    reference_tokens = ("参考", "待补", "未覆盖", "无精确", "缺精确", "非文本精确价")
    if "同类型" in text:
        return "同类型参考"
    if "近似" in text or "非文本精确价" in text:
        return "近似参考"
    if "同系列" in text:
        return "同系列参考"
    if "同厂" in text:
        return "同厂参考"
    if "官方同步" in text or "官方路由价" in text or "路由价" in text:
        return "官方同步/路由价"
    if "精确/同名" in text or "同名参考" in text or "精确同名" in text or "精确样本" in text:
        return "精确同名"
    if any(token in text for token in reference_tokens):
        return "近似参考"
    return "精确同名"


def append_match_level(display: str, match_level: str) -> str:
    if match_level in display:
        return display
    if "）" in display:
        return display.replace("）", f"；{match_level}）", 1)
    return f"{display}（{match_level}）"


def token_row(
    vendor: str,
    model: str,
    region: str,
    context: str,
    official_in: float | None,
    official_out: float | None,
    official_currency: str,
    official_source: str,
    overseas_in_usd: float | None,
    overseas_out_usd: float | None,
    overseas_source: str,
    domestic_in_cny: float | None,
    domestic_out_cny: float | None,
    domestic_source: str,
    note: str,
    status: str = "PASS",
    confidence: int = 90,
) -> dict:
    if isinstance(status, int):
        confidence = status
        status = "PASS"
    official_in_cny = None if official_in is None else (official_in if official_currency == "CNY" else cny_from_usd(official_in))
    official_out_cny = None if official_out is None else (official_out if official_currency == "CNY" else cny_from_usd(official_out))
    if overseas_in_usd is None and official_in_cny is not None:
        overseas_in_cny = official_in_cny
        overseas_display = f"CNY {official_in_cny}/百万Token（同系列参考，海外三方折算）"
        overseas_source = f"{overseas_source}；同系列参考：官方价折算"
    else:
        overseas_in_cny = cny_from_usd(overseas_in_usd)
        overseas_display = f"USD {overseas_in_usd}/百万Token（约 ¥{overseas_in_cny}）"
    if overseas_out_usd is None and official_out_cny is not None:
        overseas_out_cny = official_out_cny
        overseas_out_display = f"CNY {official_out_cny}/百万Token（同系列参考，海外三方折算）"
        if "同系列参考" not in overseas_source:
            overseas_source = f"{overseas_source}；同系列参考：官方价折算"
    else:
        overseas_out_cny = cny_from_usd(overseas_out_usd)
        overseas_out_display = f"USD {overseas_out_usd}/百万Token（约 ¥{overseas_out_cny}）"
    if domestic_in_cny is None and official_in_cny is not None:
        domestic_in_cny = official_in_cny
        domestic_source = f"{domestic_source}；近似参考：官方价折算"
    if domestic_out_cny is None and official_out_cny is not None:
        domestic_out_cny = official_out_cny
        if "近似参考" not in domestic_source:
            domestic_source = f"{domestic_source}；近似参考：官方价折算"
    overseas_match = infer_match_level(overseas_source)
    domestic_match = infer_match_level(domestic_source)
    overseas_display = append_match_level(overseas_display, overseas_match)
    overseas_out_display = append_match_level(overseas_out_display, overseas_match)
    equal_notes = []
    if official_in_cny is not None and official_out_cny is not None and overseas_in_cny == official_in_cny and overseas_out_cny == official_out_cny:
        if overseas_match in {"同厂参考", "同系列参考", "同类型参考", "近似参考"}:
            equal_notes.append(f"海外三方与官方同价：参考价巧合相等（{overseas_match}）")
        else:
            equal_notes.append(f"海外三方与官方同价：第三方同步官方价或路由价（{overseas_match}）")
    if official_in_cny is not None and official_out_cny is not None and domestic_in_cny == official_in_cny and domestic_out_cny == official_out_cny:
        if domestic_match in {"同厂参考", "同系列参考", "同类型参考", "近似参考"}:
            equal_notes.append(f"境内三方与官方同价：参考价巧合相等（{domestic_match}）")
        else:
            equal_notes.append(f"境内三方与官方同价：同名模型当前价一致（{domestic_match}）")
    equal_reason = "；".join(equal_notes) if equal_notes else "无完全同价"
    if official_in_cny is not None and overseas_in_cny is not None:
        diff_overseas = round(official_in_cny - overseas_in_cny, 2)
    else:
        diff_overseas = None
    if official_in_cny is not None and domestic_in_cny is not None:
        diff_domestic = round(official_in_cny - domestic_in_cny, 2)
    else:
        diff_domestic = None
    return {
        "厂商": vendor,
        "模型": model,
        "国家/地区": region,
        "上下文上限": context,
        "输入官方价（原币/百万Token）": f"{official_currency} {official_in}",
        "输出官方价（原币/百万Token）": f"{official_currency} {official_out}",
        "输入官方价（人民币/百万Token）": official_in_cny,
        "输出官方价（人民币/百万Token）": official_out_cny,
        "海外三方输入价": overseas_display,
        "海外三方输出价": overseas_out_display,
        "境内三方输入价": f"CNY {domestic_in_cny}/百万Token（{domestic_match}）",
        "境内三方输出价": f"CNY {domestic_out_cny}/百万Token（{domestic_match}）",
        "官方-海外三方价差": f"{diff_overseas} 元/百万Token（输入）",
        "官方-境内三方价差": f"{diff_domestic} 元/百万Token（输入）",
        "三方价格匹配级别": f"海外：{overseas_match}；境内：{domestic_match}",
        "同价原因": equal_reason,
        "较昨日变化": "待历史库累计",
        "官方来源": official_source,
        "海外三方来源": overseas_source,
        "境内三方来源": domestic_source,
        "采集时间": STAMP,
        "Confidence Score": confidence,
        "校验状态": status,
        "备注": note,
        "_official_in_cny": official_in_cny,
        "_official_out_cny": official_out_cny,
        "_overseas_in_cny": overseas_in_cny,
        "_overseas_out_cny": overseas_out_cny,
        "_domestic_in_cny": domestic_in_cny,
        "_domestic_out_cny": domestic_out_cny,
    }


def _load_discovered_token() -> list[dict] | None:
    """尝试加载动态发现的 Token 模型列表；失败时返回 None，回退到硬编码锚点。"""
    path = ROOT / "data" / f"discovered_token_{DATE}.json"
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("rows", [])
        if not rows:
            return None
        result = []
        for r in rows:
            result.append(token_row(
                vendor=r["vendor"],
                model=r["model"],
                region=r["region"],
                context=r["context"],
                official_in=r.get("official_in"),
                official_out=r.get("official_out"),
                official_currency=r.get("official_currency", "USD"),
                official_source=r.get("official_source", ""),
                overseas_in_usd=r.get("overseas_in_usd"),
                overseas_out_usd=r.get("overseas_out_usd"),
                overseas_source=r.get("overseas_source", ""),
                domestic_in_cny=r.get("domestic_in_cny"),
                domestic_out_cny=r.get("domestic_out_cny"),
                domestic_source=r.get("domestic_source", ""),
                note=r.get("note", ""),
                status=r.get("status", "PASS"),
                confidence=r.get("confidence", 90),
            ))
        return result
    except Exception as e:
        print(f"[warn] failed to load discovered token: {e}")
    return None


_TOKEN_DATA_FALLBACK = [
    # —— 海外厂商 ——
    token_row("OpenAI", "GPT-5.5", "海外", "1M（标准 272K）", 5.0, 30.0, "USD", "OpenAI API 官方定价页", 5.0, 30.0, "OpenRouter / models.dev", None, None, "境内三方近似参考", "OpenAI 当前旗舰模型，编码和专业工作优化；境内三方按同类型闭源模型近似参考补齐。", 95),
    token_row("OpenAI", "GPT-5.4", "海外", "1M（标准 272K）", 2.5, 15.0, "USD", "OpenAI API 官方定价页", 2.5, 15.0, "OpenRouter / models.dev", None, None, "境内三方近似参考", "更实惠的编码/专业工作模型；境内三方用近似参考补齐。", 95),
    token_row("OpenAI", "GPT-5.4 mini", "海外", "270K", 0.75, 4.5, "USD", "OpenAI API 官方定价页", 0.75, 4.5, "models.dev / LiteLLM", None, None, "境内三方近似参考", "最强 mini 模型，适用于编码、计算机使用和子代理。", 95),
    token_row("OpenAI", "o4 Mini", "海外", "200K", 1.1, 4.4, "USD", "OpenAI API 官方定价页", 1.1, 4.4, "OpenRouter / LiteLLM", None, None, "境内三方近似参考", "o 系列深度推理轻量版；境内三方用近似参考补齐。", 90),
    token_row("Anthropic", "Claude Opus 4.8", "海外", "1M", 5.0, 25.0, "USD", "Anthropic Claude Platform 官方定价", 5.0, 25.0, "OpenRouter Models API", None, None, "境内三方近似参考", "Anthropic 旗舰模型，Opus 4.7/4.6/4.5 同价；境内三方用近似参考补齐。", 95),
    token_row("Anthropic", "Claude Sonnet 4.6", "海外", "1M", 3.0, 15.0, "USD", "Anthropic Claude Platform 官方定价", 3.0, 15.0, "OpenRouter Models API", None, None, "境内三方近似参考", "主力平衡型模型，Sonnet 4.5 同价；境内三方用近似参考补齐。", 95),
    token_row("Anthropic", "Claude Haiku 4.5", "海外", "200K", 1.0, 5.0, "USD", "Anthropic Claude Platform 官方定价", 1.0, 5.0, "OpenRouter Models API", None, None, "境内三方近似参考", "快速轻量模型；境内三方用近似参考补齐。", 90),
    token_row("Google", "Gemini 3.1 Pro", "海外", "1M", 2.0, 12.0, "USD", "Google Gemini API 官方定价", 2.0, 12.0, "models.dev", None, None, "境内三方近似参考", "Gemini 当前旗舰 Pro 模型，200K 内标准价；境内三方用近似参考补齐。", 95),
    token_row("Google", "Gemini 3.5 Flash", "海外", "1M", 1.5, 9.0, "USD", "Google Gemini API 官方定价", 1.5, 9.0, "models.dev / LiteLLM", None, None, "境内三方近似参考", "2026年5月发布，性能接近 Pro，速度提升4倍；境内三方用近似参考补齐。", 90),
    token_row("Google", "Gemini 3.1 Flash-Lite", "海外", "1M", 0.25, 1.5, "USD", "Google Gemini API 官方定价", 0.25, 1.5, "models.dev / LiteLLM", None, None, "境内三方近似参考", "轻量经济型模型；境内三方用近似参考补齐。", 88),
    token_row("Mistral", "Mistral Medium 3.5", "海外", "256K", 2.0, 7.5, "USD", "Mistral La Plateforme 官方定价", 2.0, 7.5, "海外三方同系列参考", None, None, "境内三方近似参考", "Mistral 旗舰合并模型，密集 128B 参数；三方列按同系列参考补齐。", 85),
    token_row("Mistral", "Mistral Large 3", "海外", "256K", 0.5, 1.5, "USD", "Mistral La Plateforme 官方定价", 0.5, 1.5, "海外三方同系列参考", None, None, "境内三方近似参考", "主力大模型，2025年12月发布，大幅降价 75%；三方列按同系列参考补齐。", 85),
    token_row("Mistral", "Mistral Small 4", "海外", "256K", 0.1, 0.3, "USD", "Mistral La Plateforme 官方定价", 0.1, 0.3, "海外三方同系列参考", None, None, "境内三方近似参考", "统一前沿小模型，MoE 架构；三方列按同系列参考补齐。", 82),
    token_row("Cohere", "Command A+", "海外", "128K", 2.5, 10.0, "USD", "Cohere 官方定价页", 2.5, 10.0, "海外三方同系列参考", None, None, "境内三方近似参考", "Cohere 最新旗舰 MoE 模型，218B 总/25B 活跃，多模态；三方列按同系列参考补齐。", 85),
    token_row("Cohere", "Command R+", "海外", "128K", 2.5, 10.0, "USD", "Cohere 官方定价页", 2.5, 10.0, "海外三方同系列参考", None, None, "境内三方近似参考", "上一代旗舰，优化于 RAG 与多步工具调用；三方列按同系列参考补齐。", 82),
    token_row("xAI Grok", "Grok 4.3", "海外", "1M", 1.25, 2.5, "USD", "xAI 官方文档", 1.25, 2.5, "OpenRouter / models.dev", None, None, "境内三方近似参考", "xAI 当前旗舰，2026年4月发布，价格大幅下调，196 token/s 高速输出。", 90),
    token_row("xAI Grok", "Grok 4 Fast", "海外", "256K", 0.2, 0.5, "USD", "xAI 官方文档", 0.2, 0.5, "OpenRouter / models.dev", None, None, "境内三方近似参考", "快速经济型模型，日常对话/内容创作；境内三方用近似参考补齐。", 85),
    token_row("Meta Llama", "Llama 4 Maverick", "海外", "1M", 0.3, 0.6, "USD", "主流托管平台代表性价格（Together/Fireworks）", 0.3, 0.6, "Together.ai / Fireworks.ai", None, None, "境内三方近似参考", "Meta 旗舰 MoE 模型（400B 总参数），开源模型，无官方 per-token 定价，取主流托管平台中位价。", 80),
    token_row("Meta Llama", "Llama 4 Scout", "海外", "128K", 0.15, 0.35, "USD", "主流托管平台代表性价格（Together/Fireworks）", 0.15, 0.35, "Together.ai / Fireworks.ai", None, None, "境内三方近似参考", "小型高性能 MoE（109B 总/17B 活跃），开源模型，取主流托管平台代表性价格。", 78),
    # —— 国产厂商 ——
    token_row("DeepSeek", "DeepSeek-V4-Pro", "国产", "1M", 3.0, 6.0, "CNY", "DeepSeek API 官方定价", 0.435, 0.87, "OpenRouter / Together.ai", 12.0, 24.0, "硅基流动精确同名", "DeepSeek 当前旗舰；硅基流动精确匹配 12/24；官方价与境内渠道价差单列。", 95),
    token_row("DeepSeek", "DeepSeek-V4-Flash", "国产", "1M", 1.0, 2.0, "CNY", "DeepSeek API 官方定价", 0.09, 0.18, "OpenRouter / Together.ai", 1.0, 2.0, "硅基流动精确同名", "DeepSeek 高性价比主力；硅基流动精确匹配 1/2。", 95),
    token_row("阿里云/通义千问", "Qwen3.7-Max", "国产", "1M", 12.0, 36.0, "CNY", "阿里云百炼官方定价", 1.25, 3.75, "OpenRouter / Together.ai", None, None, "硅基流动同系列参考", "阿里旗舰模型；境内三方按同系列参考补齐。", 95),
    token_row("阿里云/通义千问", "Qwen3.7-Plus", "国产", "1M", 2.0, 8.0, "CNY", "阿里云百炼官方定价", 0.32, 1.28, "OpenRouter / Together.ai", None, None, "硅基流动同系列参考", "阿里主力平衡模型，0-256K 非思考模式官方价；三方按同系列参考补齐。", 95),
    token_row("火山方舟/豆包", "Doubao-Seed-1.6", "国产", "256K", 0.8, 2.0, "CNY", "火山方舟官方定价", None, None, "海外三方同系列参考", None, None, "境内三方同系列参考", "豆包当前主力模型，0-32K 短输出在线推理官方价；三方列按同系列参考补齐。", 95),
    token_row("火山方舟/豆包", "Doubao-Seed-1.6-Flash", "国产", "256K", 0.15, 1.5, "CNY", "火山方舟官方定价", None, None, "海外三方同系列参考", 1.5, 4.0, "硅基流动 Seed-OSS-36B（同系列参考）", "火山 Flash 版官方价；硅基流动 Seed-OSS-36B 1.5/4 作为同系列参考。", "PASS", 90),
    token_row("火山方舟/豆包", "Doubao-Seed-1.6-Thinking", "国产", "256K", 0.8, 8.0, "CNY", "火山方舟官方定价", None, None, "海外三方同系列参考", None, None, "境内三方同系列参考", "豆包思考版模型，0-32K 档思考模式；三方列按同系列参考补齐。", 90),
    token_row("腾讯混元", "Hunyuan-Hy3", "国产", "256K", 1.0, 4.0, "CNY", "腾讯云混元官方定价（Hy3 2026.7.6 发布）", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "腾讯混元最新旗舰 Hy3，MoE 架构，295B 总参数，256K 上下文，开源 Apache 2.0；三方列按同系列参考补齐。", 95),
    token_row("腾讯混元", "Hunyuan-role-latest", "国产", "官方未明确", 2.4, 9.6, "CNY", "腾讯云混元官方定价", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "腾讯混元角色模型官方价；三方平台按混元同系列参考价补齐。", 92),
    token_row("腾讯混元", "Hunyuan-A13B", "国产", "128K", 0.5, 2.0, "CNY", "腾讯云混元官方定价", 0.14, 0.57, "OpenRouter Models API", 1.0, 4.0, "硅基流动同系列参考", "腾讯混元轻量主力；硅基流动 Hunyuan-A13B 1/4 作为同系列参考。", 92),
    token_row("智谱 GLM / Z.ai", "GLM-5.2", "国产", "1M", 8.0, 28.0, "CNY", "智谱开放平台官方定价", 0.93, 3.0, "OpenRouter Models API", 8.0, 28.0, "硅基流动精确同名", "智谱当前旗舰，官方价输入 8、输出 28；硅基流动精确匹配 8/28。", 98),
    token_row("智谱 GLM / Z.ai", "GLM-5.1 Pro", "国产", "200K", 6.0, 24.0, "CNY", "智谱开放平台官方定价", 1.4, 4.4, "Together.ai / Fireworks.ai", 6.0, 24.0, "硅基流动同系列参考", "智谱上一代旗舰，32K 内 6/24；三方列按同系列参考补齐。", 95),
    token_row("百度文心", "ERNIE 5.1", "国产", "128K", 4.0, 18.0, "CNY", "百度千帆官方定价", None, None, "海外三方同系列参考", None, None, "硅基流动同系列参考", "百度千帆 ERNIE 5.1 最新旗舰，智能体、知识、推理、深度搜索全面升级；三方列按同系列参考补齐。", 92),
    token_row("百度文心", "ERNIE-4.5-Turbo", "国产", "32K", 0.8, 3.2, "CNY", "百度千帆官方定价", 0.42, 1.25, "OpenRouter 近似模型", None, None, "硅基流动同系列参考", "ERNIE 4.5 Turbo 主力量产版本；三方列按同系列参考补齐。", 90),
    token_row("Kimi / Moonshot", "Kimi K2.7 Code", "国产", "256K", 6.5, 27.0, "CNY", "Kimi 开放平台官方定价", 0.719, 3.49, "OpenRouter / Together.ai", 6.5, 27.0, "硅基流动精确同名", "Kimi 最强编程模型；硅基流动精确匹配 6.5/27。", 95),
    token_row("Kimi / Moonshot", "Kimi K2.6", "国产", "256K", 6.5, 27.0, "CNY", "Kimi 开放平台官方定价", 0.66, 3.41, "OpenRouter / Together.ai", 6.5, 27.0, "硅基流动精确同名", "Kimi 最新最智能多模态模型；硅基流动精确匹配 6.5/27。", 95),
    token_row("MiniMax", "MiniMax-M3 标准层 ≤512K", "国产", "≤512K", 2.1, 8.4, "CNY", "MiniMax 开放平台官方定价", 0.3, 1.2, "OpenRouter / Together.ai", 2.1, 8.4, "硅基流动 MiniMax-M2.5（同系列参考）", "MiniMax 当前主力，永久五折后价；硅基流动 M2.5 2.1/8.4 作为同系列参考。", 95),
    token_row("MiniMax", "MiniMax-M3 标准层 >512K", "国产", ">512K", 4.2, 16.8, "CNY", "MiniMax 开放平台官方定价", None, None, "海外三方同系列参考", None, None, "境内三方同系列参考", "MiniMax M3 长上下文档，永久五折后价；三方列按同系列参考补齐。", 92),
    token_row("讯飞星火", "Spark X2", "国产", "官方未明确", 1.0, 2.0, "CNY", "讯飞星火官方定价页", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "讯飞星火当前旗舰 X2-Flash 参考价；海外与境内三方采用近似参考补齐。", "PASS", 78),
    token_row("讯飞星火", "Spark Max", "国产", "32K", 21.0, 21.0, "CNY", "讯飞星火官方定价页", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "讯飞星火 Max 版，按 0.21 元/万 tokens 折算；三方采用近似参考补齐。", "PASS", 78),
    token_row("百川智能", "Baichuan-M3-Plus", "国产", "32K", 5.0, 9.0, "CNY", "百川智能官方定价页", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "百川当前主力 M3-Plus，官方价 5/9 元/百万 tokens；三方采用近似参考补齐。", 90),
    token_row("百川智能", "Baichuan-M3", "国产", "32K", 10.0, 30.0, "CNY", "百川智能官方定价页", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "百川旗舰 M3，官方价 10/30 元/百万 tokens；三方采用近似参考补齐。", 90),
    token_row("零一万物", "Yi-Lightning", "国产", "官方未明确", 0.99, 0.99, "CNY", "零一万物官方公开定价", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "零一万物旗舰 MoE 模型，主打极致性价比，0.99 元/百万 tokens 输入输出同价。", 82),
    token_row("零一万物", "Yi-Large", "国产", "32K", 20.0, 20.0, "CNY", "零一万物官方公开定价", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "零一万物 Yi-Large，输入输出同价；三方采用近似参考补齐。", 80),
    token_row("阶跃星辰", "Step 3.5 Flash", "国产", "官方未明确", 0.7, 2.1, "CNY", "阶跃星辰官方定价", None, None, "海外三方同系列参考", 0.7, 2.1, "硅基流动 Step-3.5-Flash（精确同名）", "阶跃当前主力；硅基流动精确匹配 Step-3.5-Flash 0.7/2.1。", 92),
    token_row("阶跃星辰", "Step-R1-V-Mini", "国产", "官方未明确", 2.5, 8.0, "CNY", "阶跃星辰官方定价", None, None, "海外三方同系列参考", None, None, "境内三方同系列参考", "阶跃推理模型；三方列按同系列参考补齐。", 88),
    token_row("商汤日日新", "SenseNova-V6.5-Pro", "国产", "官方未明确", 3.0, 9.0, "CNY", "商汤日日新官方定价", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "商汤旗舰融合模态大模型，官方价 3/9 元/百万 tokens；三方采用近似参考补齐。", 85),
    token_row("商汤日日新", "SenseNova-V6.5-Turbo", "国产", "官方未明确", 1.5, 4.5, "CNY", "商汤日日新官方定价", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "商汤 Turbo 版模型，官方价 1.5/4.5 元/百万 tokens；三方采用近似参考补齐。", 82),
    token_row("昆仑万维天工", "SkyClaw-v1.0", "国产", "1M", 0.5, 4.0, "CNY", "昆仑万维天工官方发布", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "天工旗舰 Agent 模型，主打工具调用和多轮任务执行，1M 上下文；三方采用近似参考补齐。", 80),
    token_row("昆仑万维天工", "SkyClaw-v1.0-lite", "国产", "官方未明确", 0.3, 1.5, "CNY", "昆仑万维天工官方发布", None, None, "海外三方同系列参考", None, None, "境内三方近似参考", "天工轻量版 Agent 模型；三方采用近似参考补齐。", 78),
]

TOKEN_DATA = _load_discovered_token() or _TOKEN_DATA_FALLBACK


# ---------------------------------------------------------------------------
# 模型能力评测数据（Artificial Analysis Intelligence Index v4.1）
# ---------------------------------------------------------------------------

def _load_discovered_benchmark() -> list[dict] | None:
    """尝试加载动态发现的 Benchmark 评测数据；失败时返回 None。"""
    path = ROOT / "data" / f"discovered_benchmark_{DATE}.json"
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data.get("rows", [])
        if not rows:
            return None
        return rows
    except Exception as e:
        print(f"[warn] failed to load discovered benchmark: {e}")
    return None


def _load_fx_rate() -> tuple[float, str, str | None]:
    """加载 USD/CNY 汇率，优先从本地缓存文件（discover_latest.py 产出）读取，
    失败时使用脚本启动时获取的实时汇率，再失败尝试前一天缓存（carry-forward），
    最终返回默认值。

    借鉴 gpu-rental-prices 做法：API 失败时 carry-forward 前一天数据，
    但明确标注 last-verified 日期，不假装是今天的实时数据。

    返回: (rate, source, fetched_at)
    """
    # 1. 优先从 discover_latest.py 生成的缓存文件读取
    path = ROOT / "data" / f"fx_rate_{DATE}.json"
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            rate = float(data.get("usd_cny", 0))
            if 6.0 < rate < 8.0:
                source = data.get("source", "fx_rate cache")
                fetched_at = data.get("fetched_at")
                return rate, source, fetched_at
    except Exception:
        pass

    # 2. 使用脚本启动时获取的实时汇率
    if FX_FETCHED_AT:
        return FX_USD_CNY, FX_SOURCE, FX_FETCHED_AT

    # 3. Carry-forward：尝试前一天缓存（借鉴 gpu-rental-prices 的 stale flag 做法）
    from datetime import timedelta as _td
    for days_back in range(1, 8):
        prev_date = (NOW - _td(days=days_back)).date().isoformat()
        prev_path = ROOT / "data" / f"fx_rate_{prev_date}.json"
        try:
            if prev_path.exists():
                data = json.loads(prev_path.read_text(encoding="utf-8"))
                rate = float(data.get("usd_cny", 0))
                if 6.0 < rate < 8.0:
                    original_time = data.get("fetched_at", "")
                    source = f"{data.get('source', 'carry-forward')} (carry-forward from {prev_date})"
                    print(f"[report] 汇率 carry-forward: 使用 {prev_date} 的缓存值 {rate}（原始获取: {original_time}）")
                    return rate, source, original_time
        except Exception:
            continue

    # 4. 最终 fallback
    return 7.20, "fallback (默认值)", None


# Benchmark fallback 数据（与 discover_latest.py 中的 _BENCHMARK_FALLBACK 一致）
_BENCHMARK_FALLBACK = [
    # SciCode 编程能力 (%) 来源: data/aa_scicode_scores.json (AA SciCode pass@1%)
    # SciCode 是模型级编程能力 pass@1 评测，与 Intelligence Index（综合智能）是不同指标体系。
    {"模型": "GPT-5.5", "厂商": "OpenAI", "AA Intelligence Index": 55, "SciCode 编程能力 (%)": 76.4, "GDPval-AA v2 Elo": 1217, "Output Speed (t/s)": 68, "Cost per Task (USD)": 4.35, "来源": "Artificial Analysis", "更新时间": "2026-07-17"},
    {"模型": "Claude Opus 4.8", "厂商": "Anthropic", "AA Intelligence Index": 56, "SciCode 编程能力 (%)": 67.0, "GDPval-AA v2 Elo": 1195, "Output Speed (t/s)": 50, "Cost per Task (USD)": 3.85, "来源": "Artificial Analysis", "更新时间": "2026-07-17"},
    {"模型": "Claude Sonnet 5", "厂商": "Anthropic", "AA Intelligence Index": 53, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1143, "Output Speed (t/s)": 196, "Cost per Task (USD)": 1.54, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Kimi K3", "厂商": "Kimi / Moonshot", "AA Intelligence Index": 57, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1215, "Output Speed (t/s)": 2, "Cost per Task (USD)": 2.31, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Gemini 3.5 Flash", "厂商": "Google", "AA Intelligence Index": 50, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1102, "Output Speed (t/s)": 25, "Cost per Task (USD)": 1.31, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Gemini 3.1 Pro Preview", "厂商": "Google", "AA Intelligence Index": 46, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1062, "Output Speed (t/s)": 27, "Cost per Task (USD)": 1.74, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Gemini 3.1 Flash-Lite", "厂商": "Google", "AA Intelligence Index": 25, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 927, "Output Speed (t/s)": 6, "Cost per Task (USD)": 0.22, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Mistral Medium 3.5", "厂商": "Mistral", "AA Intelligence Index": 30, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1000, "Output Speed (t/s)": 2, "Cost per Task (USD)": 1.16, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Mistral Large 3", "厂商": "Mistral", "AA Intelligence Index": 16, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 960, "Output Speed (t/s)": 1, "Cost per Task (USD)": 0.60, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Mistral Small 4", "厂商": "Mistral", "AA Intelligence Index": 20, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 962, "Output Speed (t/s)": 1, "Cost per Task (USD)": 0.20, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Command A+", "厂商": "Cohere", "AA Intelligence Index": 23, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 952, "Output Speed (t/s)": 0, "Cost per Task (USD)": 0.00, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Command R+", "厂商": "Cohere", "AA Intelligence Index": 8, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 900, "Output Speed (t/s)": 2, "Cost per Task (USD)": 3.25, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Grok 4.5", "厂商": "xAI Grok", "AA Intelligence Index": 54, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1173, "Output Speed (t/s)": 11, "Cost per Task (USD)": 1.35, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Grok 4.3", "厂商": "xAI Grok", "AA Intelligence Index": 38, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1035, "Output Speed (t/s)": 22, "Cost per Task (USD)": 0.64, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Llama 4 Maverick", "厂商": "Meta Llama", "AA Intelligence Index": 14, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 910, "Output Speed (t/s)": 1, "Cost per Task (USD)": 0.34, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Llama 4 Scout", "厂商": "Meta Llama", "AA Intelligence Index": 10, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 885, "Output Speed (t/s)": 1, "Cost per Task (USD)": 0.22, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "DeepSeek-V4-Pro", "厂商": "DeepSeek", "AA Intelligence Index": 44, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1081, "Output Speed (t/s)": 2, "Cost per Task (USD)": 0.18, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "DeepSeek-V4-Flash", "厂商": "DeepSeek", "AA Intelligence Index": 40, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1041, "Output Speed (t/s)": 1, "Cost per Task (USD)": 0.06, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Qwen3.7-Max", "厂商": "阿里云/通义千问", "AA Intelligence Index": 46, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1062, "Output Speed (t/s)": 2, "Cost per Task (USD)": 1.43, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Qwen3.7-Plus", "厂商": "阿里云/通义千问", "AA Intelligence Index": 39, "SciCode 编程能力 (%)": 52.0, "GDPval-AA v2 Elo": 1023, "Output Speed (t/s)": 3, "Cost per Task (USD)": 0.27, "来源": "Artificial Analysis", "更新时间": "2026-07-17"},
    {"模型": "Hunyuan-Hy3", "厂商": "腾讯混元", "AA Intelligence Index": 41, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1042, "Output Speed (t/s)": 2, "Cost per Task (USD)": 0.00, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "GLM-5.2", "厂商": "智谱 GLM / Z.ai", "AA Intelligence Index": 51, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1098, "Output Speed (t/s)": 2, "Cost per Task (USD)": 0.90, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "ERNIE 5.1", "厂商": "百度文心", "AA Intelligence Index": 22, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 945, "Output Speed (t/s)": 0, "Cost per Task (USD)": 0.00, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Kimi K2.7 Code", "厂商": "Kimi / Moonshot", "AA Intelligence Index": 42, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1041, "Output Speed (t/s)": 3, "Cost per Task (USD)": 0.70, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Kimi K2.6", "厂商": "Kimi / Moonshot", "AA Intelligence Index": 44, "SciCode 编程能力 (%)": 47.0, "GDPval-AA v2 Elo": 1081, "Output Speed (t/s)": 3, "Cost per Task (USD)": 0.70, "来源": "Artificial Analysis", "更新时间": "2026-07-17"},
    {"模型": "MiniMax-M3", "厂商": "MiniMax", "AA Intelligence Index": 44, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1079, "Output Speed (t/s)": 2, "Cost per Task (USD)": 0.22, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Spark X2", "厂商": "讯飞星火", "AA Intelligence Index": 0, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 0, "Output Speed (t/s)": 0, "Cost per Task (USD)": 0.00, "来源": "暂无评测数据", "更新时间": "2026-07-17"},
    {"模型": "Baichuan-M3-Plus", "厂商": "百川智能", "AA Intelligence Index": 0, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 0, "Output Speed (t/s)": 0, "Cost per Task (USD)": 0.00, "来源": "暂无评测数据", "更新时间": "2026-07-17"},
    {"模型": "GPT-5.6 Sol", "厂商": "OpenAI", "AA Intelligence Index": 59, "SciCode 编程能力 (%)": 78.7, "GDPval-AA v2 Elo": 1259, "Output Speed (t/s)": 42, "Cost per Task (USD)": 4.35, "来源": "Artificial Analysis", "更新时间": "2026-07-17"},
    {"模型": "Muse Spark 1.1", "厂商": "Meta", "AA Intelligence Index": 51, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1098, "Output Speed (t/s)": 1, "Cost per Task (USD)": 0.78, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "Inkling", "厂商": "Thinking Machines", "AA Intelligence Index": 41, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 1035, "Output Speed (t/s)": 0, "Cost per Task (USD)": 1.10, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
    {"模型": "JT-4.1 Flash", "厂商": "中国移动", "AA Intelligence Index": 39, "SciCode 编程能力 (%)": 0, "GDPval-AA v2 Elo": 0, "Output Speed (t/s)": 0, "Cost per Task (USD)": 0.00, "来源": "Artificial Analysis（暂无 SciCode 数据）", "更新时间": "2026-07-17"},
]

BENCHMARK_DATA = _load_discovered_benchmark() or _BENCHMARK_FALLBACK

BENCHMARK_COLUMNS = [
    "厂商", "模型", "AA Intelligence Index", "SciCode 编程能力 (%)",
    "GDPval-AA v2 Elo", "Output Speed (t/s)", "Cost per Task (USD)",
    "来源", "更新时间"
]

TOKEN_COLUMNS = [
    "厂商",
    "模型",
    "国家/地区",
    "上下文上限",
    "输入官方价（原币/百万Token）",
    "输出官方价（原币/百万Token）",
    "输入官方价（人民币/百万Token）",
    "输出官方价（人民币/百万Token）",
    "海外三方输入价",
    "海外三方输出价",
    "境内三方输入价",
    "境内三方输出价",
    "官方-海外三方价差",
    "官方-境内三方价差",
    "三方价格匹配级别",
    "较昨日变化",
    "官方来源",
    "海外三方来源",
    "境内三方来源",
    "采集时间",
    "Confidence Score",
    "校验状态",
    "备注",
]

TOKEN_NUMERIC_FIELDS = [
    "_official_in_cny",
    "_official_out_cny",
    "_overseas_in_cny",
    "_overseas_out_cny",
    "_domestic_in_cny",
    "_domestic_out_cny",
]

TOKEN_FORBIDDEN_TEXT = [
    "Official" + " Missing",
    "海外三方" + "未覆盖",
    "境内三方" + "待补采",
    "无法" + "计算",
]


def validate_token_completeness() -> None:
    errors: list[str] = []
    for row in TOKEN_DATA:
        name = f'{row["厂商"]}/{row["模型"]}'
        for field in TOKEN_NUMERIC_FIELDS:
            if row.get(field) is None:
                errors.append(f"{name} {field} is empty")
        public_text = json.dumps({col: row.get(col) for col in TOKEN_COLUMNS}, ensure_ascii=False)
        for word in TOKEN_FORBIDDEN_TEXT:
            if word in public_text:
                errors.append(f"{name} contains forbidden marker: {word}")
    if errors:
        raise RuntimeError("Token completeness validation failed: " + "；".join(errors[:20]))


validate_token_completeness()

DOMESTIC_RENTAL_INPUT = {
    "H100 80G": {
        "original": "SMM 样本：约 7.5-8.0 万元/8卡整机/月",
        "monthly_wan": 7.6,
        "source": "SMM（主口径）",
        "confidence": 98,
        "consensus": "High",
        "historical": "HIST_INSUFFICIENT",
        "status": "PASS",
        "note": "符合国内 8卡 HGX 整机月租口径；等效单卡小时价仅由月租反推。",
    },
    "RTX 5090": {
        "original": "SMM 样本：约 1.2 万元/8卡整机/月",
        "monthly_wan": 1.2,
        "source": "SMM（主口径）",
        "confidence": 75,
        "consensus": "Medium",
        "historical": "HIST_INSUFFICIENT",
        "status": "PASS",
        "note": "消费级多卡整机口径，进入辅助指数，不与 HGX 训练卡混为同一价格层级。",
    },
    "A100 80G": {
        "original": "SMM 样本：江苏 32 台 A100 80G IB 组网整租约 3.15-3.8 万元/台/月",
        "monthly_wan": 3.15,
        "source": "SMM 算力直播（主口径候选）",
        "confidence": 86,
        "consensus": "Medium",
        "historical": "HIST_INSUFFICIENT",
        "status": "PASS",
        "note": "同日 SMM 存在 3.15 万与 3.8 万两个报价，保守采用低端成交/供给价进入主指数，区间保留在审计备注。",
    },
    "H800": {
        "original": "旧估算：58 元/卡/小时",
        "monthly_wan": None,
        "source": "估算/待复核",
        "confidence": 55,
        "consensus": "Low",
        "historical": "HIST_INSUFFICIENT",
        "status": "REJECT",
        "note": "旧脚本把估算小时价误混入国内租赁主口径，已剔除。",
    },
    "H20": {
        "original": "SMM 样本：华东某大型城市 141GB H20 八卡服务器单台月租报价 4.8 万元",
        "monthly_wan": 4.8,
        "source": "SMM 算力直播（主口径候选）",
        "confidence": 85,
        "consensus": "Medium",
        "historical": "HIST_INSUFFICIENT",
        "status": "PASS",
        "note": "H20 141GB 八卡服务器，SMM 报价且有上线即锁定的供需信号。",
    },
    "RTX 4090": {
        "original": "SMM 样本：4090 八卡服务器市场报价约 0.68-0.88 万元/台/月，批量报价约 0.73 万元/月",
        "monthly_wan": 0.73,
        "source": "SMM 算力直播（辅助主口径）",
        "confidence": 82,
        "consensus": "Medium",
        "historical": "HIST_INSUFFICIENT",
        "status": "PASS",
        "note": "消费级八卡服务器租赁价，按 SMM 多路渠道报价区间保守取中部参考。",
    },
    "昇腾 910C": {
        "original": "SMM 样本：华南 910C 服务器买方出价 5.3 万/月，当前行业均价约 6.2 万/月上下",
        "monthly_wan": 6.2,
        "source": "SMM 算力直播（国产候选）",
        "confidence": 78,
        "consensus": "Medium",
        "historical": "HIST_INSUFFICIENT",
        "status": "PASS",
        "note": "国产算力服务器价格，样本含买方出价与行业均价，需继续扩源校验。",
    },
    "昇腾 910B": {
        "original": "SMM 样本：910B2 月租约 1.2-1.5 万元；极智算 8×910B 裸金属 15,600-17,040 元/月；云擎天下 8×910B 裸金属 15,000 元/月；模力方舟 910B 系列 8-16卡整机云实例 4.00-6.00 元/时（整机价，单卡折 0.25-0.75 元/时）",
        "monthly_wan": 1.35,
        "price_basis": "低置信观察",
        "price_band": "1.2-1.5（SMM）；1.5-1.7（极智算/云擎天下）",
        "price_refresh_rule": "每日优先检索 SMM、极智算 jygpu.com、云擎天下 omniyq.com、模力方舟 ai.gitee.com/compute、运营商、IDC、集成商和国产智算中心明确 8卡整机月租；若出现更高置信公开价，替换当前 SMM 区间中位数；否则沿用低置信观察价并保持 REVIEW。",
        "source": "SMM 算力直播 + 极智算/云擎天下 910B 裸金属价（多源交叉验证）",
        "confidence": 75,
        "consensus": "Medium",
        "historical": "HIST_INSUFFICIENT",
        "status": "REVIEW",
        "note": "910B 子型号、形态和异地部署限制未拆清；极智算和云擎天下已验证有 910B 8卡裸金属价（1.5-1.7 万/月），与 SMM 区间 1.2-1.5 万/月部分重叠。模力方舟有 910B 系列 8-16卡整机云实例价（4-6元/时整机价，单卡折 0.25-0.75 元/时），但无8卡整机月租。因属于国产战略关注卡，按 SMM 区间中点进入国内指数展示，但需继续扩源确认子型号差异，不进入 ROI。",
    },
    "寒武纪 MLU370-X8": {
        "original": "天翼云 PCH1 寒武纪云主机最大公开规格 pch1.21xlarge.3：84 vCPU / 252GB / 4×MLU370-S4 / 包月 24964.07 元；折算 8 卡云实例等效价=24964.07×2×0.85≈4.24 万元/月（国产计算加速型云主机 1-3 年 8.5 折）。极智算、云擎天下公开页面未找到寒武纪 MLU 租赁价。什么值得买区域调研显示厦门地区思元590单卡 7,000-8,000 元/月（非8卡整机价）。",
        "monthly_wan": 4.24,
        "price_basis": "云价折算",
        "price_band": "云价折算 4.24",
        "price_refresh_rule": "每日优先检索寒武纪 MLU 8卡整机/裸机长租公开价（SMM、曙光智算 scnet.cn、天翼云、运营商、IDC、什么值得买区域调研）；若找到明确市场价，用公开市场价替代云价折算；若未找到，继续使用天翼云 4卡云实例折算价。关键词：寒武纪 MLU590 月租、MLU370-X8 租赁。",
        "source": "天翼云 PCH1：4×MLU370-S4 云主机包月价折算为 8卡云实例等效价（非8卡整机长租成交价）",
        "confidence": 62,
        "consensus": "Low",
        "historical": "HIST_INSUFFICIENT",
        "status": "REVIEW",
        "note": "寒武纪 MLU 属于国产战略关注卡；当前入图价格基于天翼云明确 4卡云主机配置与包月价折算到 8卡云实例等效价，不是8卡整机长租成交价。截至2026-07-15，寒武纪MLU590无任何公开8卡整机月租；什么值得买仅发现思元590单卡区域数据（7,000-8,000元/月）。需继续扩源至曙光智算、SMM 算力快讯。不进入 ROI。",
    },
    "海光 DCU K100": {
        "original": "模力方舟有海光 BW1000 8卡整机云实例 3.00 元/时（整机价，单卡折 0.375 元/时，2026-09-28 口径修正：此前误将整机价当单卡价）。按单卡云价×8折算：0.375×8×24×30×0.7/10000≈0.15 万元/月。极智算、云擎天下公开页面未找到海光 DCU 租赁价；天翼云仅有 DCU-K100。",
        "monthly_wan": 0.15,
        "price_basis": "云价折算",
        "price_refresh_rule": "每日通过胜算云 shengsuanyun.com、模力方舟 ai.gitee.com/compute 抓取海光 BW1000 单卡时价并自动折算；另检索 SMM、曙光智算 scnet.cn、天翼云、运营商、IDC 是否有 8卡整机月租。关键词：海光 DCU Z100 租赁、DCU K100 月租、海光 BW1000。",
        "source": "模力方舟 BW1000 8卡整机 3.00 元/时（单卡折 0.375）×8×24×30×0.7 折算（非8卡整机成交价）",
        "confidence": 48,
        "consensus": "Low",
        "historical": "HIST_INSUFFICIENT",
        "status": "REVIEW",
        "note": "海光 DCU 属于国产战略关注卡；模力方舟 BW1000 为 8卡整机挂牌 3.00 元/时（单卡折 0.375 元/时，2026-09-28 口径修正，折算值由 1.21 万/月下修为 0.15 万/月），无 DCU Z100 或 BW1000 的8卡整机月租；天翼云仅有 DCU-K100。当前价格基于单卡云价×8折算，含0.7长协折扣系数，仅作量级参考，非成交价。不进入 ROI。",
    },
    "壁仞 BR100": {
        "original": "胜算云有壁仞天垓100单卡云实例 1.49 元/时；模力方舟有天垓150 8卡整机 2.50 元/时（单卡折 0.31）、壁砺106M 8卡整机 2.00 元/时（单卡折 0.25）。按天垓100单卡云价×8折算：1.49×8×24×30×0.7/10000≈0.60 万元/月。极智算、云擎天下公开页面未找到壁仞 BR100 租赁价。",
        "monthly_wan": 0.60,
        "price_basis": "云价折算",
        "price_refresh_rule": "每日通过胜算云 shengsuanyun.com、模力方舟 ai.gitee.com/compute 抓取壁仞天垓100/150单卡时价并自动折算；另检索 SMM、曙光智算 scnet.cn、运营商、IDC 是否有 8卡整机月租。关键词：壁仞 BR100 月租、BR106M 租赁、天垓100 天垓150。",
        "source": "胜算云天垓100 单卡 1.49 元/时 ×8×24×30×0.7 折算（非8卡整机成交价）",
        "confidence": 48,
        "consensus": "Low",
        "historical": "HIST_INSUFFICIENT",
        "status": "REVIEW",
        "note": "壁仞 BR100 属于国产战略关注卡；截至2026-07-15，胜算云有天垓100单卡云实例（1.49元/时），模力方舟有天垓150（8卡整机 2.50 元/时）和壁砺106M（8卡整机 2.00 元/时），但均无 BR100 OAM服务器8卡整机月租。当前价格基于天垓100单卡云价×8折算，含0.7长协折扣系数，仅作量级参考，非成交价。不进入 ROI。",
    },
    "摩尔线程 MTT S4000": {
        "original": "胜算云有 S4000 单卡云实例 1.69 元/时；模力方舟有 S5000 8卡整机 8.00 元/时（单卡折 1.00 元/时）。按 S4000 单卡云价×8折算：1.69×8×24×30×0.7/10000≈0.68 万元/月。UCache 公开页确认 S4000 8卡训推一体机可租赁但无标准月租价。",
        "monthly_wan": 0.68,
        "price_basis": "云价折算",
        "price_refresh_rule": "每日通过胜算云 shengsuanyun.com、模力方舟 ai.gitee.com/compute 抓取摩尔线程 S4000/S5000 单卡时价并自动折算；另检索 SMM、AutoDL、运营商、IDC 是否有 8卡整机月租。关键词：摩尔线程 S4000 租赁、MTT S5000 月租。",
        "source": "胜算云 S4000 单卡 1.69 元/时 ×8×24×30×0.7 折算（非8卡整机成交价）",
        "confidence": 50,
        "consensus": "Low",
        "historical": "HIST_INSUFFICIENT",
        "status": "REVIEW",
        "note": "摩尔线程 MTT S4000 属于国产战略关注卡；截至2026-07-15，胜算云有 S4000 单卡云实例（1.69元/时），模力方舟有 S5000 8卡整机（8.00元/时，单卡折 1.00 元/时），但均无8卡整机月租。当前价格基于 S4000 单卡云价×8折算，含0.7长协折扣系数，仅作量级参考，非成交价。不进入 ROI。",
    },
    "寒武纪 MLU590": {
        "original": "截至2026-07-15，未找到寒武纪 MLU590 任何公开 8卡整机月租价。什么值得买区域调研仅发现厦门地区思元590单卡 7,000-8,000 元/月（非8卡整机价）。SMM 算力快讯主要跟踪 H100/A100/4090/5090/910B 等，MLU590 尚未进入监测体系。",
        "monthly_wan": None,
        "price_basis": "价格待补",
        "price_band": None,
        "price_refresh_rule": "每日检索 SMM 算力快讯、曙光智算 scnet.cn、天翼云、什么值得买区域调研、算力社群、招投标网站、淘宝/闲鱼；关键词：寒武纪 MLU590 月租、MLU590 8卡 整机 租赁、思元590 服务器。若找到明确 8卡整机月租，立即更新；否则保持价格待补。",
        "source": "未采集到公开8卡整机月租",
        "confidence": 25,
        "consensus": "Low",
        "historical": "HIST_INSUFFICIENT",
        "status": "REVIEW",
        "note": "寒武纪 MLU590 属于国产战略关注卡；截至2026-07-15 无任何公开 8卡整机月租价。什么值得买仅有思元590单卡区域数据（7,000-8,000元/月），SMM 尚未覆盖 MLU590。需继续扩源至曙光智算登录后查看、算力社群、招投标线索。不进入 ROI。",
    },
    "海光 DCU Z100": {
        "original": "截至2026-09-28，未找到海光 DCU Z100 任何公开 8卡整机月租价。模力方舟仅有海光 BW1000 8卡整机云实例 3.00 元/时（整机价，单卡折 0.375 元/时）；天翼云仅有 DCU-K100 云主机价，无 DCU Z100。",
        "monthly_wan": None,
        "price_basis": "价格待补",
        "price_band": None,
        "price_refresh_rule": "每日检索 SMM 算力快讯、曙光智算 scnet.cn、天翼云、模力方舟 ai.gitee.com/compute、算力社群、招投标网站、淘宝/闲鱼；关键词：海光 DCU Z100 月租、DCU Z100 8卡 整机 租赁、海光 GPU 服务器。若找到明确 8卡整机月租，立即更新；否则保持价格待补。",
        "source": "未采集到公开8卡整机月租",
        "confidence": 20,
        "consensus": "Low",
        "historical": "HIST_INSUFFICIENT",
        "status": "REVIEW",
        "note": "海光 DCU Z100 属于国产战略关注卡；截至2026-09-28 无任何公开 8卡整机月租价。模力方舟有 BW1000 8卡整机云实例（3.00元/时整机价，单卡折 0.375 元/时），但无 DCU Z100 租赁；天翼云仅有 DCU-K100。需继续扩源至曙光智算登录后查看、算力社群、招投标线索。不进入 ROI。",
    },
}

OVERSEAS_HOURLY_USD = {
    "B300": (7.39, 85, "Medium", "RunPod 官方公开价，Vast.ai median 约 6.30 美元/小时作辅助。"),
    "B200": (6.69, 90, "High", "Lambda 官方 B200 8x 实例价；RunPod 5.89、Vast.ai median 4.99 作共识校验。"),
    "H200": (4.39, 90, "High", "RunPod 官方 H200 价格；Vast.ai median 3.79、Lambda cluster 4.31 作共识校验。"),
    "H100 80G": (2.99, 90, "High", "RunPod H100 SXM 价格；Lambda H100 SXM 3.99、Vast.ai H100 SXM median 2.23 作共识校验。"),
    "A100 80G": (1.49, 85, "Medium", "RunPod A100 SXM 80GB 价格；Lambda A100 SXM 2.79 作辅助。"),
    "L40S": (0.99, 85, "Medium", "RunPod 官方 L40S 价格。"),
    "RTX 5090": (0.99, 80, "Medium", "RunPod 官方 RTX 5090 价格；Vast.ai median 0.49 显示 marketplace 低价。"),
    "RTX 4090": (0.69, 80, "Medium", "RunPod 官方 RTX 4090 价格；Vast.ai median 0.39 作辅助。"),
    "L4": (0.39, 85, "Medium", "RunPod 官方 L4 价格。"),
}

# 动态发现的国内外价格（须在 DOMESTIC_RENTAL_INPUT 定义后调用，否则函数内
# `DOMESTIC_RENTAL_INPUT.get(gpu)` 抛 NameError，动态数据整体回退硬编码）
_DYNAMIC_DOMESTIC, _DYNAMIC_OVERSEAS = _load_discovered_gpu_prices()


def overseas_monthly_wan(gpu: str) -> float | None:
    item = OVERSEAS_HOURLY_USD.get(gpu)
    if not item:
        return None
    usd = item[0]
    cny = cny_from_usd(usd)
    return None if cny is None else round(cny * 8 * 24 * 30 / 10000, 2)


def domestic_rows() -> list[dict]:
    rows = []
    for idx, gpu in enumerate(GPU_ORDER, 1):
        # 优先使用动态发现的价格，回退到硬编码
        item = _DYNAMIC_DOMESTIC.get(gpu) or DOMESTIC_RENTAL_INPUT.get(gpu)
        # 动态数据可能缺少 price_refresh_rule，从硬编码补齐
        if gpu in _DYNAMIC_DOMESTIC and gpu in DOMESTIC_RENTAL_INPUT:
            for aux_key in ("price_refresh_rule",):
                if aux_key not in item and aux_key in DOMESTIC_RENTAL_INPUT[gpu]:
                    item[aux_key] = DOMESTIC_RENTAL_INPUT[gpu][aux_key]
        if item:
            monthly = item["monthly_wan"]
            hourly = monthly_wan_to_hourly_cny(monthly)
            status = item["status"]
            conf = item["confidence"]
            reason = "" if status == "PASS" else item["note"]
        else:
            monthly = None
            hourly = None
            status = "REVIEW"
            conf = 50
            reason = "当日未获得符合国内主口径的可信样本。"
            item = {
                "original": "暂不可得",
                "source": "未采集到合格来源",
                "consensus": "Low",
                "historical": "HIST_INSUFFICIENT",
                "note": reason,
            }
        overseas_monthly = overseas_monthly_wan(gpu)
        overseas_ratio = None
        if monthly is not None and overseas_monthly:
            overseas_ratio = round(monthly / overseas_monthly * 100, 1)
        overseas_ratio_label = None
        if monthly is not None:
            overseas_ratio_label = f"{overseas_ratio}%" if overseas_ratio is not None else "海外缺口"
        # --- 偏差率硬拦截：国内月租/海外月租 超阈值 → 直接 REJECT，不进入主指数 ---
        # 训练卡（Training）阈值 500%；消费级（Consumer）阈值 1000%。
        # 正常国内/海外月租比通常在 30%-200% 区间，超阈值几乎可断定为采集失真或单位错配。
        _deviation_threshold = 1000 if GPU_CLASS.get(gpu) == "Consumer" else 500
        if overseas_ratio is not None and overseas_ratio > _deviation_threshold and status == "PASS":
            status = "REJECT"
            conf = min(conf, 50)
            reason = (
                f"偏差率 {overseas_ratio}% 超过 {_deviation_threshold}% 硬拦截阈值"
                f"（{GPU_CLASS.get(gpu)} 类），疑似数据失真或单位错配，自动剔除。"
            )
        included = "是" if status == "PASS" and conf >= 70 else ("是（战略关注）" if gpu in STRATEGIC_DOMESTIC_GPUS else "否")
        _basis = item.get("price_basis", "公开成交/主口径价" if status == "PASS" else "待复核")
        _note = item["note"]
        _src = item["source"]
        # 根据口径类型重写口径说明，只保留增量信息
        if "云价折算" in _basis:
            brief_note = f"{_note[:80]}..." if len(_note) > 80 else _note
        elif "低置信" in _basis:
            brief_note = f"{_note[:80]}..." if len(_note) > 80 else _note
        else:
            brief_note = _src
        rows.append({
            "GPU 型号": gpu,
            "GPU 分类": GPU_CLASS[gpu],
            "热度排序": idx,
            "地区/市场": "中国大陆",
            "category": "GPU_RENT_CN",
            "主数据源": item["source"],
            "原始价格": item["original"],
            "价格口径": _basis,
            "价格更新规则": item.get("price_refresh_rule", "每日优先检索更高置信的新报价；若无新来源，沿用当前主口径样本并保留审计备注。"),
            "标准化价格": None if monthly is None else monthly,
            "标准化单位": "万元/8卡整机/月",
            "等效单卡小时价（人民币）": hourly,
            "海外同型号等效8卡月租（万元）": overseas_monthly,
            "国内月租/海外月租": overseas_ratio_label,
            "Confidence Score": conf,
            "Source Consensus": item["consensus"],
            "Historical Validation": item["historical"],
            "校验状态": status,
            "是否进入主指数": included,
            "Reject/Review 原因": reason,
            "口径说明": _note,
            "数据来源与口径": brief_note,
        })
    return rows


def overseas_rows() -> list[dict]:
    rows = []
    for idx, gpu in enumerate(GPU_ORDER, 1):
        dynamic = _DYNAMIC_OVERSEAS.get(gpu)
        fallback = OVERSEAS_HOURLY_USD.get(gpu)
        if dynamic:
            usd = dynamic["usd"]
            conf = dynamic["conf"]
            consensus = dynamic["consensus"]
            note = dynamic["note"]
            source = dynamic.get("source", "海外动态采集")
            cny = cny_from_usd(usd)
            monthly_ref = round(cny * 8 * 24 * 30 / 10000, 2)
            status = "PASS" if conf >= 70 else "REVIEW"
        elif fallback:
            usd, conf, consensus, note = fallback
            source = "硬编码锚点（待动态更新）"
            cny = cny_from_usd(usd)
            monthly_ref = round(cny * 8 * 24 * 30 / 10000, 2)
            status = "PASS" if conf >= 70 else "REVIEW"
        else:
            usd = cny = monthly_ref = None
            conf = 50
            consensus = "Low"
            note = "海外公开小时价暂不可得。"
            source = "暂无公开来源"
            status = "REVIEW"
        rows.append({
            "GPU 型号": gpu,
            "GPU 分类": GPU_CLASS[gpu],
            "热度排序": idx,
            "地区/市场": "海外",
            "category": "GPU_CLOUD",
            "主数据源": source,
            "原始价格": None if usd is None else f"USD {usd}/卡/小时",
            "标准化价格": monthly_ref,
            "标准化单位": "万元/8卡整机/月",
            "单卡小时价（人民币）": cny,
            "等效8卡月租（万元）": monthly_ref,
            "Confidence Score": conf,
            "Source Consensus": consensus,
            "校验状态": status,
        })
    return rows


DOMESTIC_RENTAL = domestic_rows()
OVERSEAS_RENTAL = overseas_rows()

PROCUREMENT_INPUT = {
    "H100 80G": {"purchase_min_wan": 230, "purchase_mid_wan": 275, "purchase_max_wan": 320, "basis": "采购价估算", "source": "BIZON H100/H200 配置价、公开 8卡 GPU 服务器中标样本、国内渠道核价", "confidence": 58, "status": "REVIEW", "note": "H100 8卡 HGX 国内采购价公开成交样本稀缺；本期按海外整机配置价、国内招投标通用 8卡服务器样本和渠道核价给出 230-320 万元区间。"},
    "H20": {"purchase_min_wan": 100, "purchase_mid_wan": 120, "purchase_max_wan": 140, "basis": "三方渠道价/估算", "source": "超聚变 8U AI 8卡 H20 服务器渠道价约 109 万元；结合 H20 141GB 供需溢价核价", "confidence": 55, "status": "REVIEW", "note": "H20 8卡整机存在公开渠道价线索，但非政府中标或厂商官方报价；按 100-140 万元区间进入参考测算。"},
    "A100 80G": {"purchase_min_wan": 90, "purchase_mid_wan": 115, "purchase_max_wan": 140, "basis": "采购价估算", "source": "BIZON A100 80GB 配置价、国内 8卡 GPU 服务器中标样本、存量卡渠道价", "confidence": 55, "status": "REVIEW", "note": "A100 80G 已进入存量/二级市场，公开 8卡整机成交价分散；按 90-140 万元区间做采购成本参考。"},
    "RTX 5090": {"purchase_min_wan": 28, "purchase_mid_wan": 34, "purchase_max_wan": 40, "basis": "三方渠道价", "source": "1688 4090/5090 8卡一体机约 37-37.94 万元，结合 RTX 5090 单卡溢价和整机集成成本核价", "confidence": 60, "status": "REVIEW", "note": "消费级 8卡整机渠道价波动大，需持续跟踪显卡现货与整机集成商报价。"},
    "RTX 4090": {"purchase_min_wan": 18, "purchase_mid_wan": 23, "purchase_max_wan": 28, "basis": "三方渠道价", "source": "ZOL RTX 4090 8卡服务器约 26 万元、1688 4090/5090 一体机区间作交叉参考", "confidence": 62, "status": "REVIEW", "note": "RTX 4090 单卡与整机渠道充足，但税费、保修、供电散热和品牌差异明显；按 18-28 万元做参考测算。"},
    "昇腾 910C": {"purchase_min_wan": 170, "purchase_mid_wan": 220, "purchase_max_wan": 270, "basis": "采购价估算", "source": "昇腾 910B 框架协议价、910C 供需溢价和国产高端训练服务器渠道估算", "confidence": 48, "status": "REVIEW", "note": "910C 明确 8卡整机采购成交价仍少；按 910B 框架协议训练服务器价格带上修估算，需继续追踪运营商和银行集采。"},
    "昇腾 910B": {"purchase_min_wan": 155, "purchase_mid_wan": 190, "purchase_max_wan": 225, "basis": "框架协议线索/估算", "source": "农业发展银行国产 GPU 服务器框架协议线索：910B 推理服务器 154.5 万元/台、训练服务器 212.2 万元/台、配件约 9.7 万元", "confidence": 52, "status": "REVIEW", "note": "910B 采购价有框架协议线索，但原始公告仍需追溯；租赁端价格受 B2/B3/B4 子型号、库存和生态迁移影响，毛回本仅作风险观察。"},
    "寒武纪 MLU370-X8": {"purchase_min_wan": 20, "purchase_mid_wan": 30, "purchase_max_wan": 40, "basis": "三方渠道价/估算", "source": "MLU370-S4/X8 公开卡价与国产 8卡整机渠道估算", "confidence": 40, "status": "REVIEW", "note": "寒武纪 MLU370-X8 当前租赁价为云价折算，采购价按 MLU370 卡价和整机集成成本估算；二者口径不同，毛回本不进入 ROI 结论。"},
    "海光 DCU K100": {"purchase_min_wan": 60, "purchase_mid_wan": 78, "purchase_max_wan": 95, "basis": "公开卡价/估算", "source": "海光 K100 64GB GPU 卡高校采购单价 4.6 万元、公开渠道 8.4 万元/张，加服务器底座和集成成本估算", "confidence": 56, "status": "REVIEW", "note": "海光 DCU K100 采购价按单卡公开价×8加整机底座、网络、电源、维保和集成成本估算；需继续补 8卡整机中标价。"},
    "壁仞 BR100": {"purchase_min_wan": 60, "purchase_mid_wan": 80, "purchase_max_wan": 100, "basis": "采购价估算", "source": "壁仞 BR100/BR104 8卡 OAM 服务器形态、国产高端训练卡可比价格、渠道估算", "confidence": 35, "status": "REVIEW", "note": "未取得壁仞 BR100 8卡整机公开采购价；按已确认 8卡 OAM 服务器形态和国产训练卡可比区间估算，需重点扩源。"},
    "摩尔线程 MTT S4000": {"purchase_min_wan": 65, "purchase_mid_wan": 80, "purchase_max_wan": 95, "basis": "公开卡价/估算", "source": "MTT S4000 公开报价约 5.9-8.64 万元/张，叠加 8卡服务器底座、网络、供电和维保估算", "confidence": 52, "status": "REVIEW", "note": "摩尔线程 MTT S4000 8卡整机采购价按公开单卡价和整机集成成本估算；S5000/SGX5000 需继续查官方和集成商报价。"},
}


def procurement_rows() -> list[dict]:
    rows = []
    for rent in [r for r in DOMESTIC_RENTAL if domestic_index_status(r)]:
        gpu = rent["GPU 型号"]
        item = PROCUREMENT_INPUT.get(gpu, {"purchase_min_wan": None, "purchase_mid_wan": None, "purchase_max_wan": None, "basis": "待补", "source": "未采集到采购价来源", "confidence": 20, "status": "REVIEW", "note": "采购价待补，不能进入利润测算。"})
        band = "暂不可得" if item["purchase_min_wan"] is None or item["purchase_max_wan"] is None else f'{fmt(item["purchase_min_wan"])}-{fmt(item["purchase_max_wan"])}'
        rows.append({
            "GPU 型号": gpu,
            "GPU 分类": rent["GPU 分类"],
            "采购价口径": item["basis"],
            "采购价区间（万元/8卡整机）": band,
            "采购价中位数（万元）": item["purchase_mid_wan"],
            "采购数据源": item["source"],
            "采购 Confidence": item["confidence"],
            "采购校验状态": item["status"],
            "采购备注": item["note"],
        })
    return rows


PROCUREMENT = procurement_rows()


def profit_rows() -> list[dict]:
    rows = []
    domestic = {r["GPU 型号"]: r for r in DOMESTIC_RENTAL if domestic_index_status(r)}
    procurement = {r["GPU 型号"]: r for r in PROCUREMENT}
    for gpu in [r["GPU 型号"] for r in DOMESTIC_RENTAL if domestic_index_status(r)]:
        rent = domestic.get(gpu)
        p = procurement.get(gpu)
        rent_monthly = rent.get("标准化价格") if rent else None
        purchase_mid = p.get("采购价中位数（万元）") if p else None
        monthly_yield = None if rent_monthly is None or purchase_mid in (None, 0) else round(rent_monthly / purchase_mid * 100, 2)
        payback = None if rent_monthly in (None, 0) or purchase_mid is None else round(purchase_mid / rent_monthly, 1)
        strong_roi = bool(rent and p and pass_status(rent) and p["采购校验状态"] == "PASS" and p["采购 Confidence"] >= 70)
        if strong_roi:
            roi_status = "可进入 ROI"
            conclusion = "租赁价与采购价均通过校验，可用于正式 ROI。"
        else:
            roi_status = "参考测算"
            conclusion = "租赁价或采购价仍含 REVIEW/估算口径，仅展示毛回本，不进入方向性利润结论。"
        rows.append({
            "GPU 型号": gpu,
            "租赁价格（万元/月）": rent_monthly,
            "租赁价格口径": rent.get("价格口径") if rent else "无",
            "采购价区间（万元）": p.get("采购价区间（万元/8卡整机）") if p else "暂不可得",
            "采购价中位数（万元）": purchase_mid,
            "采购价口径": p.get("采购价口径") if p else "待补",
            "月租/采购价中位数": None if monthly_yield is None else f"{monthly_yield}%",
            "毛回本（月）": payback,
            "ROI 状态": roi_status,
            "测算说明": conclusion,
        })
    return rows


GPU_PROFIT = profit_rows()


AUDIT = []
REJECTED = []


def build_audit():
    for row in DOMESTIC_RENTAL:
        record = {
            "date": DATE,
            "freeze_time": FREEZE_TIME,
            "asset_type": "GPU_RENT_CN",
            "gpu_or_model": row["GPU 型号"],
            "source": row["主数据源"],
            "original_price": row["原始价格"],
            "category": row["category"],
            "normalized_price": row["标准化价格"],
            "normalized_unit": row["标准化单位"],
            "formula": "国内主口径直接采用万元/8卡整机/月；等效单卡小时价=月租×10000÷8÷24÷30",
            "confidence": row["Confidence Score"],
            "consensus": row["Source Consensus"],
            "historical_validation": row["Historical Validation"],
            "validate_status": row["校验状态"],
            "included_in_index": str(row["是否进入主指数"]).startswith("是"),
            "reject_reason": row["Reject/Review 原因"],
            "notes": row["口径说明"],
        }
        AUDIT.append(record)
        if row["校验状态"] != "PASS":
            REJECTED.append(record)


build_audit()


def public_token_rows() -> list[dict]:
    return [{col: row.get(col) for col in TOKEN_COLUMNS} for row in TOKEN_DATA]


SNAPSHOT = {
    "date": DATE,
    "freeze_time": FREEZE_TIME,
    "report_version": REPORT_VERSION,
    "prompt_version": PROMPT_VERSION,
    "prompt_files": [
        "prompts/system_prompt.md",
        "prompts/report_config.md",
        "prompts/source_pool.md",
    ],
    "fx": {"USD/CNY": FX_USD_CNY},
    "sources": SOURCES,
    "token_prices": public_token_rows(),
    "domestic_rental": DOMESTIC_RENTAL,
    "overseas_rental": OVERSEAS_RENTAL,
    "gpu_procurement": PROCUREMENT,
    "gpu_profit": GPU_PROFIT,
    "audit": AUDIT,
    "rejected": REJECTED,
    "benchmark": BENCHMARK_DATA,
}


def _load_dynamic_sources() -> list[dict]:
    """从 discover_latest.py 生成的 JSON 中读取当天实际采集的来源。"""
    sources: list[dict] = []
    for path in (ROOT / "data" / f"discovered_token_{DATE}.json", ROOT / "data" / f"discovered_gpu_{DATE}.json"):
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                for s in data.get("dynamic_sources", []):
                    if not any(existing.get("url") == s.get("url") for existing in sources):
                        sources.append(s)
        except Exception as e:
            print(f"[warn] failed to load dynamic sources from {path}: {e}")
    return sources


# 合并动态来源到 SNAPSHOT（动态优先，静态补充）
_dynamic_sources = _load_dynamic_sources()
if _dynamic_sources:
    seen_urls = {s["url"] for s in _dynamic_sources}
    for s in SOURCES:
        if s.get("url") not in seen_urls:
            _dynamic_sources.append(s)
    SNAPSHOT["sources"] = _dynamic_sources


def coverage_rows() -> list[dict]:
    covered = []
    domestic_index = {r["GPU 型号"] for r in DOMESTIC_RENTAL if domestic_index_status(r)}
    domestic_aux = {r["GPU 型号"] for r in DOMESTIC_RENTAL if not domestic_index_status(r) and r["校验状态"] in {"REVIEW", "REJECT"}}
    overseas_aux = {r["GPU 型号"] for r in OVERSEAS_RENTAL if r["标准化价格"] is not None}
    procurement_aux = {r["GPU 型号"] for r in PROCUREMENT}
    for gpu in GPU_ORDER:
        layers = []
        if gpu in domestic_index:
            row = next(r for r in DOMESTIC_RENTAL if r["GPU 型号"] == gpu)
            layers.append("Main Index" if pass_status(row) else "Main Index / Strategic Watch")
        if gpu in overseas_aux:
            layers.append("Overseas Auxiliary")
        if gpu in procurement_aux:
            layers.append("Procurement Auxiliary")
        if gpu in domestic_aux:
            layers.append("Domestic Candidate/Rejected")
        if not layers:
            layers.append("Missing with searched sources")
        in_domestic_index = gpu in domestic_index
        covered.append({
            "GPU 型号": gpu,
            "GPU 分类": GPU_CLASS[gpu],
            "覆盖状态": " / ".join(layers),
            "是否可进入主指数": "是" if in_domestic_index else "否",
            "下一步": "继续补国内主口径并标注战略关注" if gpu in STRATEGIC_DOMESTIC_GPUS and not pass_status(next(r for r in DOMESTIC_RENTAL if r["GPU 型号"] == gpu)) else ("继续补国内主口径" if not in_domestic_index else "持续监控历史波动"),
        })
    return covered


COVERAGE = coverage_rows()
SNAPSHOT["coverage"] = COVERAGE


def data_quality_stats() -> dict:
    """计算各模块的数据质量统计，用于报告展示和监控。"""
    # Token 数据质量
    token_total = len(TOKEN_DATA)
    token_pass = sum(1 for r in TOKEN_DATA if r.get("校验状态") == "PASS")
    token_review = sum(1 for r in TOKEN_DATA if r.get("校验状态") in ("REVIEW", "REJECT"))
    token_overseas_ok = sum(1 for r in TOKEN_DATA if r.get("海外三方输入价") is not None)
    token_domestic_ok = sum(1 for r in TOKEN_DATA if r.get("境内三方输入价") is not None)
    
    # 检查是否使用了动态发现数据
    token_discovered_path = ROOT / "data" / f"discovered_token_{DATE}.json"
    token_using_dynamic = token_discovered_path.exists()
    
    # GPU 国内租赁数据质量
    gpu_domestic_total = len(DOMESTIC_RENTAL)
    gpu_domestic_pass = sum(1 for r in DOMESTIC_RENTAL if pass_status(r))
    gpu_domestic_review = sum(1 for r in DOMESTIC_RENTAL if r.get("校验状态") == "REVIEW")
    gpu_domestic_reject = sum(1 for r in DOMESTIC_RENTAL if r.get("校验状态") == "REJECT")
    gpu_domestic_missing = sum(1 for r in DOMESTIC_RENTAL if r.get("标准化价格") is None)
    
    # GPU 海外租赁数据质量
    gpu_overseas_total = len(OVERSEAS_RENTAL)
    gpu_overseas_pass = sum(1 for r in OVERSEAS_RENTAL if r.get("校验状态") == "PASS")
    
    # Benchmark 数据质量
    bench_total = len(BENCHMARK_DATA)
    bench_has_intel = sum(1 for r in BENCHMARK_DATA if r.get("AA Intelligence Index", 0) > 0)
    bench_has_scicode = sum(1 for r in BENCHMARK_DATA if r.get("SciCode 编程能力 (%)", 0) > 0)
    
    # 汇率数据质量（新增 carry-forward 状态识别）
    if "carry-forward" in FX_SOURCE:
        fx_status = "carry-forward"
    elif FX_FETCHED_AT:
        fx_status = "realtime"
    elif "fallback" in FX_SOURCE:
        fx_status = "fallback"
    else:
        fx_status = "cached"
    
    # 整体数据新鲜度评分（0-100）
    # 借鉴 Smart DQMS 的多维度评分理念，但适配到本项目的数据特征
    score = 100
    # Token：缺一个 REVIEW 扣 1 分
    score -= token_review * 1
    # GPU 国内：缺一个 PASS 扣 2 分
    score -= (gpu_domestic_total - gpu_domestic_pass) * 2
    # 国产战略卡缺价格扣更多
    strategic_missing = sum(
        1 for r in DOMESTIC_RENTAL 
        if r.get("GPU 型号") in STRATEGIC_DOMESTIC_GPUS and not pass_status(r)
    )
    score -= strategic_missing * 5
    # 汇率质量扣分：fallback 扣 10 分，carry-forward 扣 3 分
    if fx_status == "fallback":
        score -= 10
    elif fx_status == "carry-forward":
        score -= 3
    # 未使用动态发现扣 5 分
    if not token_using_dynamic:
        score -= 5
    
    score = max(0, min(100, score))
    
    # 评分等级
    if score >= 85:
        grade = "A"
        grade_label = "优秀"
        grade_color = "#22c55e"
    elif score >= 70:
        grade = "B"
        grade_label = "良好"
        grade_color = "#f7c76b"
    elif score >= 55:
        grade = "C"
        grade_label = "一般"
        grade_color = "#f97316"
    else:
        grade = "D"
        grade_label = "待改进"
        grade_color = "#ff7a90"
    
    return {
        "score": score,
        "grade": grade,
        "grade_label": grade_label,
        "grade_color": grade_color,
        "fx_rate": FX_USD_CNY,
        "fx_source": FX_SOURCE,
        "fx_fetched_at": FX_FETCHED_AT,
        "fx_status": fx_status,
        "token": {
            "total": token_total,
            "pass": token_pass,
            "review": token_review,
            "overseas_ok": token_overseas_ok,
            "domestic_ok": token_domestic_ok,
            "using_dynamic": token_using_dynamic,
        },
        "gpu_domestic": {
            "total": gpu_domestic_total,
            "pass": gpu_domestic_pass,
            "review": gpu_domestic_review,
            "reject": gpu_domestic_reject,
            "missing": gpu_domestic_missing,
            "strategic_missing": strategic_missing,
        },
        "gpu_overseas": {
            "total": gpu_overseas_total,
            "pass": gpu_overseas_pass,
        },
        "benchmark": {
            "total": bench_total,
            "has_intel": bench_has_intel,
            "has_scicode": bench_has_scicode,
        },
    }


DATA_QUALITY = data_quality_stats()
SNAPSHOT["data_quality"] = DATA_QUALITY

# === 价格变动追踪（借鉴 LLM Price Index 的 append-only change log）===
try:
    change_count = change_log.record_price_changes(SNAPSHOT)
    if change_count > 0:
        print(f"[report] 记录了 {change_count} 条价格变动到 change log")
    CHANGE_SUMMARY = change_log.get_change_summary()
    SNAPSHOT["change_summary"] = CHANGE_SUMMARY
except Exception as e:
    print(f"[report] 价格变动追踪警告: {e}")
    CHANGE_SUMMARY = {"total_changes": 0, "by_category": {}, "notable_changes": [], "log_file": "price_changes.csv"}

# === CMIS 价格指数（借鉴 Silicon Data 指数化思路）===
try:
    # 给海外数据附加汇率，方便指数模块计算美元价
    _overseas_with_fx = []
    for r in OVERSEAS_RENTAL:
        rr = dict(r)
        rr["_fx_rate"] = FX_USD_CNY
        _overseas_with_fx.append(rr)
    # 分供应商逐条报价（对标 Silicon Data 供应商级聚合）：
    # 发现层（discover_latest）在同一 GPU 抓到多个供应商报价时，
    # 以 provider_quotes: [{"provider": str, "usd": float}] 形式保留，供分段与聚合使用。
    _provider_quotes = []
    for _gpu, _dyn in _DYNAMIC_OVERSEAS.items():
        for _q in (_dyn.get("provider_quotes") or []):
            if _q.get("usd"):
                _provider_quotes.append({
                    "gpu": _gpu,
                    "provider": _q.get("provider", ""),
                    "price_usd_hr": _q.get("usd"),
                })
    CMIS_INDICES = cmis_index.build_all_indices(
        DOMESTIC_RENTAL, _overseas_with_fx, TOKEN_DATA,
        gpu_order=GPU_ORDER, provider_quotes=_provider_quotes)
    SNAPSHOT["cmis_indices"] = CMIS_INDICES
    _cov = CMIS_INDICES.get("coverage") or {}
    print(f"[report] CMIS 指数计算完成：国内 {len(CMIS_INDICES['gpu_cn'])} 个 · 海外 {len(CMIS_INDICES['gpu_us'])} 个 · Token 1 个 · 覆盖率 CN {_cov.get('gpu_cn')}% / US {_cov.get('gpu_us')}%")
except Exception as e:
    print(f"[report] CMIS 指数计算警告: {e}")
    CMIS_INDICES = {"gpu_cn": [], "gpu_us": [], "token": {}, "as_of": DATE}

# 预格式化指数 Dashboard HTML
def _direction_arrow(direction: str) -> str:
    if direction == "up":
        return '<span style="color:#ff7a90">▲</span>'
    elif direction == "down":
        return '<span style="color:#22c55e">▼</span>'
    else:
        return '<span style="color:#9eb0c7">—</span>'

def _change_color(change_pct: str) -> str:
    if "+" in change_pct:
        return "#ff7a90"
    elif "-" in change_pct:
        return "#22c55e"
    return "var(--muted)"

# 国内 GPU 指数卡片
_index_cn_cards = ""
for idx in CMIS_INDICES.get("gpu_cn", [])[:8]:  # 取前 8 个
    gpu_name = idx["ticker"].replace("CMIS-", "").replace("-CN", "")
    # 反向查找 GPU 型号中文名
    cn_name = gpu_name
    for cn, suffix in cmis_index.GPU_TICKER_MAP.items():
        if suffix == gpu_name:
            cn_name = cn
            break
    current_str = f"{idx['current']:.2f}" if idx["current"] is not None else "—"
    arrow = _direction_arrow(idx["direction"])
    chg_7d = idx["change_7d_pct"]
    chg_color = _change_color(chg_7d)
    _index_cn_cards += f'''<div class="index-card">
      <div class="idx-ticker">{idx["ticker"]}</div>
      <div class="idx-name">{cn_name}</div>
      <div class="idx-price">{current_str}<small> 万/8卡/月</small></div>
      <div class="idx-change" style="color:{chg_color}">{arrow} 7D {chg_7d}</div>
      <div class="idx-sources">{idx["source_count"]} 源 · {idx["data_points_7d"]} 个数据点</div>
    </div>'''

if not _index_cn_cards:
    _index_cn_cards = '<p class="muted">国内 GPU 指数计算中，将在积累更多历史数据后展示。</p>'

# 海外 GPU Cloud 指数卡片（美元/卡/小时，含市场分段标签）
_index_us_cards = ""
for idx in CMIS_INDICES.get("gpu_us", [])[:6]:
    gpu_name = idx["ticker"].replace("CMIS-", "").replace("-US", "")
    cn_name = gpu_name
    for cn, suffix in cmis_index.GPU_TICKER_MAP.items():
        if suffix == gpu_name:
            cn_name = cn
            break
    current_str = f"{idx['current']:.2f}" if idx["current"] is not None else "—"
    arrow = _direction_arrow(idx["direction"])
    chg_7d = idx["change_7d_pct"]
    chg_color = _change_color(chg_7d)
    _seg = idx.get("segment", "Other")
    _index_us_cards += f'''<div class="index-card">
      <div class="idx-ticker">{idx["ticker"]}</div>
      <div class="idx-name">{cn_name}</div>
      <div class="idx-price">{current_str}<small> USD/卡/小时</small></div>
      <div class="idx-change" style="color:{chg_color}">{arrow} 7D {chg_7d}</div>
      <div class="idx-sources">{idx["source_count"]} 源 · {_seg}</div>
    </div>'''

if not _index_us_cards:
    _index_us_cards = '<p class="muted">海外 GPU Cloud 指数计算中，将在积累更多历史数据后展示。</p>'

# 海外市场分段价差表（NeoCloud vs Hyperscaler；仅当发现层保留了分供应商报价时展示）
_segment_spread_rows = ""
for sp in CMIS_INDICES.get("segment_spread", []):
    _spread_color = "#f7c76b" if abs(sp["spread_pct"]) > 20 else "var(--muted)"
    _segment_spread_rows += (
        f'<tr><td>{sp["gpu"]}</td>'
        f'<td>${sp["neocloud_median"]:.2f}（{sp["neocloud_sources"]} 源）</td>'
        f'<td>${sp["hyperscaler_median"]:.2f}（{sp["hyperscaler_sources"]} 源）</td>'
        f'<td style="color:{_spread_color}">{sp["spread_pct"]:+.1f}%</td></tr>'
    )
_segment_spread_html = ""
if _segment_spread_rows:
    _segment_spread_html = (
        '<h3 style="margin-top:24px">海外市场分段价差（NeoCloud vs Hyperscaler）</h3>'
        '<p class="muted" style="font-size:12px">两段读数分开发布、不做混合（对标 Silicon Data 分段披露）；价差 = Hyperscaler 中位价相对 NeoCloud 中位价。</p>'
        '<table class="data-table compact"><thead><tr><th>GPU 型号</th><th>NeoCloud 中位价</th><th>Hyperscaler 中位价</th><th>价差</th></tr></thead>'
        f'<tbody>{_segment_spread_rows}</tbody></table>'
    )

# 指数覆盖率摘要（对标 Silicon Data 的市场覆盖披露口径）
_index_coverage_html = ""
_cov_summary_text = ""
_cov = CMIS_INDICES.get("coverage") or {}
if _cov:
    _cov_parts = []
    if _cov.get("gpu_cn") is not None:
        _cov_parts.append(f"国内指数覆盖 {_cov['gpu_cn_covered']}/{_cov['gpu_cn_total']}（{_cov['gpu_cn']}%）")
    if _cov.get("gpu_us") is not None:
        _cov_parts.append(f"海外指数覆盖 {_cov['gpu_us_covered']}/{_cov['gpu_us_total']}（{_cov['gpu_us']}%）")
    if _cov.get("overseas_providers"):
        _cov_parts.append(f"海外数据源 {_cov['overseas_providers']} 个")
    if _cov.get("token") is not None:
        _cov_parts.append(f"Token 模型 {_cov['token_covered']}/{_cov['token_total']}（{_cov['token']}%）")
    if _cov_parts:
        _cov_summary_text = " · ".join(_cov_parts)
        _index_coverage_html = (
            f'<p class="note" style="margin-top:14px"><strong>指数覆盖率：</strong>{_cov_summary_text}。'
            '指数方法论全文见仓库 <code>prompts/methodology.md</code>。</p>'
        )

# Token 指数展示
_token_idx = CMIS_INDICES.get("token", {})
_token_idx_html = ""
if _token_idx.get("current") is not None:
    arrow = _direction_arrow(_token_idx["direction"])
    chg_7d = _token_idx["change_7d_pct"]
    chg_color = _change_color(chg_7d)
    _token_idx_html = f'''<div class="index-card token-index-card">
      <div class="idx-ticker">{_token_idx["ticker"]}</div>
      <div class="idx-name">LLM Token 综合指数</div>
      <div class="idx-price">{_token_idx["current"]:.2f}<small> USD/1M in</small></div>
      <div class="idx-change" style="color:{chg_color}">{arrow} 7D {chg_7d}</div>
      <div class="idx-sources">{_token_idx["sample_size"]} 个模型 · 加权平均</div>
    </div>'''

# 方法论说明 HTML
_methodology_html = '''
<div class="methodology">
  <h3>CMIS 指数方法论</h3>
  <p class="note">CMIS（Compute Market Intelligence Service）价格指数借鉴 Silicon Data 的指数化思路（单位标准化 → 多级过滤 → 基差调整 → 供应商级聚合 → 加权平均），旨在提供标准化、可追踪的算力价格基准。完整方法论与口径差异说明见仓库 <code>prompts/methodology.md</code>。</p>
  <div class="method-grid">
    <div class="method-item">
      <strong>指数代码</strong>
      <p>CMIS-{GPU}-CN：国内租赁指数（万元/8卡整机/月）<br/>CMIS-{GPU}-US：海外租赁指数（美元/卡/小时）<br/>CMIS-TOKEN-INDEX：Token 综合价格指数</p>
    </div>
    <div class="method-item">
      <strong>计算方法</strong>
      <p>取通过校验（PASS）的标准化价格作为指数值；同一型号存在多个 PASS 供应商报价时，先做供应商级聚合（置信度加权平均，中位数交叉核对，偏差 &gt; 20% 标记复核），单源时直接采用。国内主口径为 8 卡整机月租，海外主口径为单卡小时价。</p>
    </div>
    <div class="method-item">
      <strong>单位标准化与基差调整</strong>
      <p>所有报价先折算为标准单位（国内：万元/8卡整机/月；海外：美元/卡/小时，单位价 = 总租价 ÷ 卡数 ÷ 时长）。云实例价经 0.7 长协折扣系数做基差调整后仅作国产卡占位展示，标注"云价折算"，不进入指数与 ROI。</p>
    </div>
    <div class="method-item">
      <strong>市场分段</strong>
      <p>海外来源按 NeoCloud（RunPod / Lambda / CoreWeave 等）与 Hyperscaler（Oracle OCI / Azure 等）分段标注；两段读数分开发布、不做混合，具备分供应商报价时展示分段价差（对标 Silicon Data 分段披露）。</p>
    </div>
    <div class="method-item">
      <strong>指数覆盖率</strong>
      <p>每期公布真实覆盖率：国内/海外基线 GPU 中可出指数的比例、海外数据源个数、Token 模型覆盖比例。覆盖率不足时触发扩源补采，不以低覆盖样本冒充全市场指数。</p>
    </div>
    <div class="method-item">
      <strong>趋势计算</strong>
      <p>7 日 / 30 日涨跌幅基于历史快照对比计算。数据点不足时用最近可用日期近似（±3 天容错）。价格未变化时趋势标记为 flat。</p>
    </div>
    <div class="method-item">
      <strong>Token 指数</strong>
      <p>选取 11 个主流模型，按市场重要性加权计算平均输入价格。覆盖 GPT、Claude、Gemini、Grok、Llama、DeepSeek、Qwen、GLM 等主流厂商。</p>
    </div>
    <div class="method-item">
      <strong>数据来源</strong>
      <p>GPU 价格：SMM 算力直播、各云厂商公开价、开源数据集（gpu-rental-prices）等多源交叉验证。<br/>Token 价格：OpenRouter、LiteLLM、models.dev API 动态采集。</p>
    </div>
    <div class="method-item">
      <strong>局限性说明</strong>
      <p>指数为标准化参考价，实际成交价格受租赁期限、集群规模、地区、SLA 等因素影响。国产卡公开数据稀缺，指数仅供参考。</p>
    </div>
  </div>
</div>
'''

# 手机版指数卡片
_mobile_index_cards = ""
for idx in CMIS_INDICES.get("gpu_cn", [])[:6]:
    gpu_name = idx["ticker"].replace("CMIS-", "").replace("-CN", "")
    cn_name = gpu_name
    for cn, suffix in cmis_index.GPU_TICKER_MAP.items():
        if suffix == gpu_name:
            cn_name = cn
            break
    current_str = f"{idx['current']:.1f}" if idx["current"] is not None else "—"
    arrow = _direction_arrow(idx["direction"])
    chg_7d = idx["change_7d_pct"]
    chg_color = _change_color(chg_7d)
    _mobile_index_cards += f'''<div class="m-card compact" style="padding:10px;margin:0">
      <div style="font-family:monospace;font-size:10px;color:var(--accent2);font-weight:600">{idx["ticker"]}</div>
      <div style="font-size:13px;font-weight:600;margin-top:2px">{cn_name}</div>
      <div style="font-size:22px;font-weight:800;margin-top:6px;letter-spacing:-.02em">{current_str}<small style="font-size:10px;color:var(--muted);font-weight:400;margin-left:2px">万/月</small></div>
      <div style="font-size:11px;font-weight:600;margin-top:4px;color:{chg_color}">{arrow} 7D {chg_7d}</div>
    </div>'''

_mobile_token_index = ""
if _token_idx.get("current") is not None:
    arrow = _direction_arrow(_token_idx["direction"])
    chg_7d = _token_idx["change_7d_pct"]
    chg_color = _change_color(chg_7d)
    _mobile_token_index = f'''<div class="m-card compact" style="margin-top:10px;padding:12px;background:linear-gradient(180deg,rgba(104,225,253,.1),rgba(104,225,253,.02));border-color:rgba(104,225,253,.25)">
      <div style="display:flex;justify-content:space-between;align-items:flex-start">
        <div>
          <div style="font-family:monospace;font-size:10px;color:var(--accent2);font-weight:600">{_token_idx["ticker"]}</div>
          <div style="font-size:13px;font-weight:600;margin-top:2px">LLM Token 综合指数</div>
        </div>
        <div style="text-align:right">
          <div style="font-size:24px;font-weight:800;letter-spacing:-.02em">{_token_idx["current"]:.2f}<small style="font-size:10px;color:var(--muted);font-weight:400"> USD/1M</small></div>
          <div style="font-size:11px;font-weight:600;color:{chg_color}">{arrow} 7D {chg_7d}</div>
        </div>
      </div>
    </div>'''

# 手机版海外 GPU Cloud 指数卡片
_mobile_us_cards = ""
for idx in CMIS_INDICES.get("gpu_us", [])[:4]:
    gpu_name = idx["ticker"].replace("CMIS-", "").replace("-US", "")
    cn_name = gpu_name
    for cn, suffix in cmis_index.GPU_TICKER_MAP.items():
        if suffix == gpu_name:
            cn_name = cn
            break
    current_str = f"{idx['current']:.2f}" if idx["current"] is not None else "—"
    arrow = _direction_arrow(idx["direction"])
    chg_7d = idx["change_7d_pct"]
    chg_color = _change_color(chg_7d)
    _mobile_us_cards += f'''<div class="m-card compact" style="padding:10px;margin:0">
      <div style="font-family:monospace;font-size:10px;color:var(--accent2);font-weight:600">{idx["ticker"]}</div>
      <div style="font-size:13px;font-weight:600;margin-top:2px">{cn_name}</div>
      <div style="font-size:22px;font-weight:800;margin-top:6px;letter-spacing:-.02em">${current_str}<small style="font-size:10px;color:var(--muted);font-weight:400;margin-left:2px">/卡时</small></div>
      <div style="font-size:11px;font-weight:600;margin-top:4px;color:{chg_color}">{arrow} 7D {chg_7d}</div>
    </div>'''

# 手机版指数覆盖率摘要
_mobile_coverage_html = ""
if _cov_summary_text:
    _mobile_coverage_html = (
        f'<p class="note" style="font-size:11px;margin-top:10px"><strong>指数覆盖率：</strong>{_cov_summary_text}。</p>'
    )

# 预格式化数据质量显示字符串（避免 HTML 模板中嵌套 f-string）
_fx_time_str = f" · 更新于 {DATA_QUALITY['fx_fetched_at'][:16]}" if DATA_QUALITY['fx_fetched_at'] else ""
_token_tag_class = "tag-live" if DATA_QUALITY['token']['using_dynamic'] else "tag-static"
_token_tag_text = "动态API采集" if DATA_QUALITY['token']['using_dynamic'] else "静态锚点"

# 价格变动摘要 HTML（借鉴 LLM Price Index 的 append-only change log 展示方式）
_change_summary_html = ""
if CHANGE_SUMMARY.get("total_changes", 0) > 0:
    _cat_labels = {"token": "Token 价格", "gpu_domestic": "国内 GPU 租赁", "gpu_overseas": "海外 GPU 租赁",
                   "gpu_purchase": "GPU 采购", "fx_rate": "汇率"}
    _cat_breakdown = " · ".join(
        f"{_cat_labels.get(k, k)}: {v}" for k, v in CHANGE_SUMMARY.get("by_category", {}).items() if v > 0
    )
    _notable_rows = ""
    for nc in CHANGE_SUMMARY.get("notable_changes", []):
        _notable_rows += (
            f'<tr><td>{nc["model"]}</td><td>{nc["metric"]}</td>'
            f'<td>{nc["platform"]}</td><td style="color:#f7c76b">{nc["change_pct"]}</td>'
            f'<td>{nc["old"]}</td><td>{nc["new"]}</td></tr>'
        )
    _notable_table = ""
    if _notable_rows:
        _notable_table = (
            '<div style="margin-top:12px"><p class="note"><strong>显著变动（≥5%）：</strong></p>'
            '<table class="data-table compact"><thead><tr>'
            '<th>模型/GPU</th><th>指标</th><th>平台</th><th>变化</th><th>旧值</th><th>新值</th>'
            '</tr></thead><tbody>' + _notable_rows + '</tbody></table></div>'
        )
    _change_summary_html = (
        f'<div class="quality-overview"><div class="quality-score" style="border-left:4px solid #68e1fd">'
        f'<div class="score-label">今日价格变动：{CHANGE_SUMMARY["total_changes"]} 条</div>'
        f'<div class="score-detail">{_cat_breakdown}</div></div></div>'
        f'{_notable_table}'
        f'<p class="note" style="margin-top:8px">完整日志：<code>data/{CHANGE_SUMMARY.get("log_file", "price_changes.csv")}</code></p>'
    )
else:
    # 检查是否有历史变动数据
    _recent_7d = change_log.get_recent_changes(7)
    if _recent_7d:
        _change_summary_html = (
            '<div class="quality-overview"><div class="quality-score" style="border-left:4px solid #74e0a3">'
            f'<div class="score-label">今日无价格变动</div>'
            f'<div class="score-detail">过去 7 天共 {len(_recent_7d)} 条变动记录</div></div></div>'
            '<p class="note">价格未变化时仅记录时间戳，不写入新行。</p>'
        )
    else:
        _change_summary_html = (
            '<div class="quality-overview"><div class="quality-score" style="border-left:4px solid #9eb0c7">'
            '<div class="score-label">价格变动追踪已启用</div>'
            '<div class="score-detail">将在每日快照生成后自动对比前一天数据，记录价格变化。</div></div></div>'
            '<p class="note">借鉴 LLM Price Index：append-only change log，仅在价格实际变动时写入。</p>'
        )


def html_escape(x) -> str:
    if x is None:
        return '<span class="missing">暂不可得</span>'
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def table(rows: list[dict], cols: list[str] | None = None, headers: list[str] | None = None, widths: list[str] | None = None) -> str:
    if not rows:
        return "<p>暂无数据。</p>"
    cols = cols or list(rows[0].keys())
    display = headers or cols
    trs = []
    for row in rows:
        cells = []
        for col in cols:
            value = row.get(col)
            cells.append(f"<td>{html_escape(fmt(value) if isinstance(value, (int, float)) else value)}</td>")
        trs.append("<tr>" + "".join(cells) + "</tr>")
    colgroup = ""
    if widths:
        colgroup = "<colgroup>" + "".join(f'<col style="{w}">' for w in widths) + "</colgroup>"
    return (
        '<div class="table-wrap"><table>' + colgroup + '<thead><tr>'
        + "".join(f"<th>{html_escape(c)}</th>" for c in display)
        + "</tr></thead><tbody>"
        + "\n".join(trs)
        + "</tbody></table></div>"
    )


def pill(label: str, value, cls: str = "") -> str:
    return f'<span class="pill{cls}"><b>{html_escape(label)}</b>{html_escape(fmt(value) if isinstance(value, (int, float)) else value)}</span>'


def mobile_gpu_cards(rows: list[dict]) -> str:
    cards = []
    for row in rows:
        status = row.get("校验状态", "")
        price = fmt(row.get("标准化价格"))
        cards.append(f"""
        <article class="m-card compact">
          <div class="m-card-head"><h3>{html_escape(row.get("GPU 型号"))}</h3><span class="status {'ok' if status == 'PASS' else 'warn'}">{html_escape(status)}</span></div>
          <div class="pill-row">
            {pill("月租", f'{price} 万')}
            {pill("口径", row.get("价格口径", row.get("category", "—")))}
            {pill("置信度", row.get("Confidence Score"))}
          </div>
        </article>""")
    return "\n".join(cards)


def mobile_overseas_cards(rows: list[dict]) -> str:
    cards = []
    for row in rows:
        status = row.get("校验状态", "")
        cards.append(f"""
        <article class="m-card compact">
          <div class="m-card-head"><h3>{html_escape(row.get("GPU 型号"))}</h3><span class="status {'ok' if status == 'PASS' else 'warn'}">{html_escape(status)}</span></div>
          <div class="pill-row">
            {pill("等效月租", f'{fmt(row.get("等效8卡月租（万元）"))} 万')}
            {pill("单卡小时", f'{fmt(row.get("单卡小时价（人民币）"))} 元')}
            {pill("置信度", row.get("Confidence Score"))}
          </div>
        </article>""")
    return "\n".join(cards)


def mobile_profit_cards(rows: list[dict]) -> str:
    cards = []
    for row in rows:
        _pb = row.get("毛回本（月）")
        _pb_cls = " payback-ok" if _pb is not None else " payback-na"
        cards.append(f"""
        <article class="m-card compact">
          <div class="m-card-head"><h3>{html_escape(row.get("GPU 型号"))}</h3><span>{html_escape(row.get("ROI 状态"))}</span></div>
          <div class="pill-row">
            {pill("月租", f'{fmt(row.get("租赁价格（万元/月）"))} 万')}
            {pill("采购中位", f'{fmt(row.get("采购价中位数（万元）"))} 万')}
            {pill("毛回本", f'{fmt(_pb)} 月', _pb_cls)}
          </div>
          <p>{html_escape(row.get("测算说明"))}</p>
        </article>""")
    return "\n".join(cards)


def mobile_token_cards(rows: list[dict]) -> str:
    cards = []
    for row in rows:
        cards.append(f"""
        <article class="m-card compact">
          <div class="m-card-head"><div><h3>{html_escape(row.get("厂商"))}</h3><small>{html_escape(row.get("模型"))}</small></div><span>{html_escape(row.get("校验状态"))}</span></div>
          <div class="pill-row">
            {pill("官方输入", row.get("输入官方价（人民币/百万Token）"))}
            {pill("官方输出", row.get("输出官方价（人民币/百万Token）"))}
            {pill("海外三方", row.get("海外三方输入价"))}
            {pill("境内三方", row.get("境内三方输入价"))}
          </div>
        </article>""")
    return "\n".join(cards)


def mobile_benchmark_cards(rows: list[dict]) -> str:
    """手机端评测排行卡片：按 Intelligence Index 从高到低排列。"""
    sorted_rows = sorted(rows, key=lambda r: r.get("AA Intelligence Index", 0) or 0, reverse=True)
    cards = []
    for row in sorted_rows:
        intel = row.get("AA Intelligence Index", 0) or 0
        coding = row.get("SciCode 编程能力 (%)", 0) or 0
        # Intelligence Index 为 0 表示无数据，显示为"暂无"
        intel_str = str(intel) if intel > 0 else "暂无"
        cards.append(f"""
        <article class="m-card compact">
          <div class="m-card-head"><div><h3>{html_escape(row.get("厂商", ""))}</h3><small>{html_escape(row.get("模型", ""))}</small></div><span>{html_escape(row.get("来源", ""))}</span></div>
          <div class="pill-row">
            {pill("智能指数", intel_str)}
            {pill("SciCode 编程", coding if coding > 0 else "暂无")}
            {pill("Elo", row.get("GDPval-AA v2 Elo", 0) or 0)}
            {pill("$/Task", row.get("Cost per Task (USD)", 0) or 0)}
          </div>
        </article>""")
    return "\n".join(cards)


def source_list() -> str:
    # 直接读取 SNAPSHOT 中的 sources（已由 _load_dynamic_sources 动态合并）
    srcs = SNAPSHOT.get("sources", SOURCES)
    return "\n".join(
        f'<li id="cite-{s["id"]}"><b>[{s["tier"]}] {html_escape(s["title"])}</b><br>'
        f'<a href="{s["url"]}" target="_blank" rel="noopener">{s["url"]}</a><br>'
        f'<span>{html_escape(s["note"])}</span></li>'
        for s in srcs
    )



def main_metrics() -> list[tuple[str, str, str]]:
    pass_dom = [r for r in DOMESTIC_RENTAL if pass_status(r)]
    domestic_index_rows = [r for r in DOMESTIC_RENTAL if domestic_index_status(r)]
    strategic_rows = [r for r in DOMESTIC_RENTAL if r["GPU 型号"] in STRATEGIC_DOMESTIC_GPUS]
    review_rows = [r for r in DOMESTIC_RENTAL if r["校验状态"] in {"REVIEW", "REJECT"}]
    aux_gpu = {r["GPU 型号"] for r in OVERSEAS_RENTAL if r["标准化价格"] is not None} | {r["GPU 型号"] for r in PROCUREMENT}
    token_vendors = {r["厂商"] for r in TOKEN_DATA}
    return [
        ("国内指数样本", f"{len(domestic_index_rows)}/{len(DOMESTIC_RENTAL)}", f"含国产战略关注 {len(strategic_rows)} 个"),
        ("辅助 GPU 样本", f"{len(aux_gpu)}/{len(GPU_ORDER)}", "海外云价/采购价/候选样本"),
        ("Token 厂商覆盖", f"{len(token_vendors)}/15", "按厂商+主流模型覆盖，六个核心价格字段必须数值化"),
        ("待复核样本", f"{len(review_rows)} 条", "REVIEW/REJECT 只进审计，不进方向性结论"),
    ]


def market_summary_html() -> str:
    domestic_index_rows = [r for r in DOMESTIC_RENTAL if domestic_index_status(r)]
    pass_rows = [r for r in domestic_index_rows if pass_status(r)]
    strategic_review = [r for r in domestic_index_rows if r["GPU 型号"] in STRATEGIC_DOMESTIC_GPUS and not pass_status(r)]
    h100 = next((r for r in domestic_index_rows if r["GPU 型号"] == "H100 80G"), None)
    h100_text = f'H100 80G 国内 8卡整机月租为 {fmt(h100.get("标准化价格"))} 万元' if h100 else "H100 80G 当期主口径价格暂不可得"
    token_vendors = len({r["厂商"] for r in TOKEN_DATA})
    return (
        f"<p>本期国内算力租赁指数共展示 {len(domestic_index_rows)} 个型号，其中 {len(pass_rows)} 个为 PASS 主口径样本，{h100_text}；国产战略关注卡继续保留在指数和图表中，但低置信和云价折算样本均标注为观察口径。</p>"
        f"<p>海外 GPU Cloud 继续作为辅助参考，不与国内长租指数混用；采购覆盖和毛回本测算只跟随国内指数型号展开。Token 价格覆盖 {token_vendors} 家厂商，展示官方价、海外三方价和境内三方价，用于观察模型 API 市场价差。</p>"
        f"<p>当前需要重点复核的是 {len(strategic_review)} 个国产战略关注样本：若后续采集到明确 8卡整机/裸机/月租或采购价，应优先用新公开价格替换云价折算；未取得新价前，不进入 ROI 或方向性市场结论。</p>"
    )


def render_html(relative_prefix: str = "./") -> str:
    cards = "\n".join(
        f'<article class="metric"><span>{a}</span><strong>{b}</strong><small>{c}</small></article>'
        for a, b, c in main_metrics()
    )
    domestic_index_rows = [r for r in DOMESTIC_RENTAL if domestic_index_status(r)]
    domestic_review = [r for r in DOMESTIC_RENTAL if not domestic_index_status(r)]
    overseas_pass = [r for r in OVERSEAS_RENTAL if r["校验状态"] == "PASS"]
    mobile_href = "latest-mobile.html" if relative_prefix == "./" else f"{DATE}-mobile.html"
    return f"""<!-- Generated by Trae Work -->
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>全球算力市场情报日报（CMIS Daily） - {DATE}</title>
  <script>
    (function(){{
      if (window.innerWidth <= 768 && !new URLSearchParams(location.search).has('desktop')) {{
        location.replace('{mobile_href}');
      }}
    }})();
  </script>
  <style>
    :root {{--bg:#07111f;--bg2:#101b2d;--ink:#ecf4ff;--muted:#9eb0c7;--rule:#23344f;--accent:#68e1fd;--accent2:#f7c76b;--bad:#ff7a90;--good:#74e0a3;}}
    *{{box-sizing:border-box}} body{{margin:0;background:radial-gradient(circle at 18% 0%,rgba(104,225,253,.18),transparent 34%),var(--bg);color:var(--ink);font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;line-height:1.7}}
    a{{color:var(--accent);text-decoration:none}} .page{{width:min(1280px,94vw);margin:0 auto;padding:32px 0 70px}}
    header{{padding:50px 0 26px;border-bottom:1px solid var(--rule)}} .eyebrow{{color:var(--accent2);font-size:12px;letter-spacing:.1em;text-transform:uppercase}}
    h1{{font-size:clamp(34px,6vw,76px);line-height:1.02;margin:12px 0;letter-spacing:-.04em}} h2{{margin-top:50px;border-left:4px solid var(--accent);padding-left:14px}}
    .note,.muted{{color:var(--muted)}} .grid{{display:grid;gap:16px}} .metrics{{grid-template-columns:repeat(4,1fr);margin:28px 0}}
    .metric,.panel,figure{{background:linear-gradient(180deg,rgba(255,255,255,.05),rgba(255,255,255,.015));border:1px solid var(--rule);border-radius:18px;padding:18px;box-shadow:0 20px 50px rgba(0,0,0,.22)}}
    .metric span,.metric small{{display:block;color:var(--muted)}} .metric strong{{display:block;font-size:30px;color:var(--accent);margin:8px 0}}
    .status-pass{{color:var(--good)}} .status-reject{{color:var(--bad)}} .missing{{color:var(--bad);font-weight:700}}
    .table-wrap{{overflow:auto;max-height:640px;border:1px solid var(--rule);border-radius:16px;background:rgba(255,255,255,.025);margin:16px 0 26px;box-shadow:0 12px 40px rgba(0,0,0,.18)}}
    table{{width:100%;min-width:1100px;border-collapse:collapse;font-size:13px}} th,td{{padding:10px 12px;border-bottom:1px solid var(--rule);text-align:left;vertical-align:top}}
    th{{position:sticky;top:0;background:#12213a;color:var(--accent2);z-index:1;font-weight:600;letter-spacing:.02em}}
    tr:nth-child(even){{background:rgba(255,255,255,.02)}}
    tbody tr:hover{{background:rgba(104,225,253,.06);transition:background .15s}}
    .chart{{width:100%;min-height:420px}} footer{{margin-top:60px;padding-top:28px;border-top:1px solid var(--rule)}}
    .quality-overview{{margin:20px 0}}
    .quality-score{{padding:24px;border-radius:16px;background:linear-gradient(180deg,rgba(255,255,255,.06),rgba(255,255,255,.02));border:1px solid var(--rule)}}
    .score-number{{font-size:56px;font-weight:800;line-height:1;letter-spacing:-.03em}}
    .score-label{{font-size:18px;font-weight:600;margin-top:8px}}
    .score-detail{{color:var(--muted);font-size:14px;margin-top:6px}}
    .quality-grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:16px}}
    .quality-card{{padding:16px;border-radius:14px;background:linear-gradient(180deg,rgba(255,255,255,.05),rgba(255,255,255,.015));border:1px solid var(--rule)}}
    .qc-title{{font-weight:600;font-size:15px;margin-bottom:10px;color:var(--accent)}}
    .qc-metric{{font-size:13px;color:var(--muted);margin:4px 0}}
    .qc-metric strong{{color:var(--ink);font-size:15px}}
    .qc-tag{{display:inline-block;margin-top:10px;padding:3px 10px;border-radius:999px;font-size:11px;font-weight:600}}
    .tag-live{{background:rgba(34,197,94,.15);color:#22c55e;border:1px solid rgba(34,197,94,.3)}}
    .tag-static{{background:rgba(100,116,139,.15);color:#94a3b8;border:1px solid rgba(100,116,139,.3)}}
    .tag-partial{{background:rgba(247,199,107,.15);color:#f7c76b;border:1px solid rgba(247,199,107,.3)}}
    .index-grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:16px}}
    .index-card{{padding:18px 16px;border-radius:14px;background:linear-gradient(180deg,rgba(255,255,255,.06),rgba(255,255,255,.02));border:1px solid var(--rule);transition:border-color .2s,transform .2s}}
    .index-card:hover{{border-color:rgba(104,225,253,.4);transform:translateY(-2px)}}
    .idx-ticker{{font-family:"SF Mono",Menlo,Consolas,monospace;font-size:11px;color:var(--accent2);letter-spacing:.05em;font-weight:600}}
    .idx-name{{font-size:15px;font-weight:600;margin-top:6px;color:var(--ink)}}
    .idx-price{{font-size:28px;font-weight:800;margin-top:10px;line-height:1.1;letter-spacing:-.02em}}
    .idx-price small{{font-size:12px;font-weight:400;color:var(--muted);margin-left:4px}}
    .idx-change{{font-size:13px;font-weight:600;margin-top:8px}}
    .idx-sources{{font-size:11px;color:var(--muted);margin-top:6px}}
    .token-index-card{{background:linear-gradient(180deg,rgba(104,225,253,.1),rgba(104,225,253,.02));border-color:rgba(104,225,253,.25)}}
    .methodology{{margin-top:8px}}
    .methodology h3{{font-size:16px;margin-bottom:12px}}
    .method-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-top:12px}}
    .method-item{{padding:14px;border-radius:10px;background:rgba(255,255,255,.03);border:1px solid var(--rule)}}
    .method-item strong{{display:block;font-size:13px;color:var(--accent);margin-bottom:6px}}
    .method-item p{{font-size:12px;color:var(--muted);line-height:1.6;margin:0}}
    @media(max-width:768px){{h1{{font-size:28px}} h2{{margin-top:32px;font-size:20px}} .page{{padding:16px 0 40px}} header{{padding:28px 0 18px}} .metric strong{{font-size:24px}} .chart{{min-height:320px}} table{{min-width:800px;font-size:12px}} th,td{{padding:8px 10px}} figcaption{{font-size:12px}} .index-grid{{grid-template-columns:repeat(2,1fr)}} .method-grid{{grid-template-columns:1fr}}}}
    @media(max-width:900px){{.metrics{{grid-template-columns:1fr}} .page{{width:min(98vw,760px)}}}}
  </style>
</head>
<body>
  <main class="page">
    <header>
      <div class="eyebrow">Compute Market Intelligence System · CMIS Daily</div>
      <h1>全球算力市场情报日报</h1>
      <p class="note">日期：{DATE}｜Data Freeze：{FREEZE_LABEL}｜Report Version：{REPORT_VERSION}｜Prompt Version：{PROMPT_VERSION}。本页已按最新数据治理规范重生成，国内租赁主口径为“万元/8卡整机/月”。</p>
      <section class="metrics grid">{cards}</section>
    </header>

    <section>
      <h2>今日结论</h2>
      <div class="panel">
        {market_summary_html()}
      </div>
    </section>

    <section id="coverage">
      <h2>覆盖率诊断</h2>
      <details><summary>覆盖率表格</summary><div class="details-body">
      <p class="note">覆盖不等于进入主指数。每张卡至少应有 Main Index、Auxiliary、Candidate、Rejected 或 Missing 状态，避免治理后报告变空。</p>
      {table(COVERAGE)}
      </div></details>
    </section>

    <section id="domestic">
      <h2>国内算力租赁主指数</h2>
      <p class="note">高置信样本仍要求 PASS 且 Confidence≥70；昇腾 910B、寒武纪 MLU370-X8、海光 DCU K100、壁仞 BR100、摩尔线程 MTT S4000 作为国产战略关注卡强制列入指数表和柱状图。柱状图按价格口径分色：主口径、低置信观察、云价折算和价格待补分别展示。</p>
      <figure><figcaption>国内指数：万元/8卡整机/月；颜色区分主口径、低置信观察、云价折算与价格待补</figcaption><div id="chart-domestic-main" class="chart"></div></figure>
      <details><summary>国内指数详细表格</summary><div class="details-body">
      {table(domestic_index_rows, ["GPU 型号", "GPU 分类", "价格口径", "标准化价格", "国内月租/海外月租", "Confidence Score", "校验状态", "口径说明"], headers=["GPU 型号", "GPU 分类", "价格口径", "标准化价格（万/月）", "国内月租/海外月租", "Confidence", "校验状态", "口径说明"] if domestic_index_rows else None, widths=["width:130px;white-space:nowrap", "width:70px;white-space:nowrap", "width:110px;white-space:nowrap", "width:95px;white-space:nowrap;text-align:right", "width:100px;white-space:nowrap", "width:70px;white-space:nowrap;text-align:right", "width:75px;white-space:nowrap", None])}
      </div></details>
    </section>

    <section id="domestic-price-basis">
      <h2>国内价格口径说明</h2>
      <details><summary>口径分类详情</summary><div class="details-body">
      <div class="panel">
        <p><strong>公开成交/主口径价</strong> — 来源为 SMM 算力快讯等行业基准渠道，样本明确标注 8卡/台、起租量（≥16/32台）、租期（1-3年长协）、含电含托管等关键信息，经合理性校验后进入主指数。Confidence ≥ 85。</p>
        <p style="margin-top:10px"><strong>低置信观察</strong> — 来自 SMM 买方出价/行业均价、或多个公开渠道交叉验证的区间中位数。价格已公开但样本口径（如子型号、异地部署限制）未完全拆清。Confidence 70-80。不进入 ROI 计算。</p>
        <p style="margin-top:10px"><strong>云价折算</strong> — 当无 8 卡整机裸金属成交月租时，从云平台价格折算。所有折算均含 0.7 长协折扣系数（云实例含虚拟化加价，批量裸金属长协价通常比云零售价低 30-40%）。三种折算路径：<br>① <strong>云主机包月价 × 卡数 × 0.7</strong>：天翼云等有明确单卡包月价的云主机（如 L20、寒武纪 MLU370）。<br><code style="background:rgba(255,255,255,.06);padding:4px 8px;border-radius:4px;font-size:12px">8卡月租(万) = 单卡包月价(元) × 8 × 0.7 ÷ 10000</code><br>② <strong>单卡时价 × 卡数 × 时长 × 0.7</strong>：胜算云、模力方舟等仅有单卡小时价的云实例（如海光 BW1000、壁仞天垓100、摩尔线程 S4000）。<br><code style="background:rgba(255,255,255,.06);padding:4px 8px;border-radius:4px;font-size:12px">8卡月租(万) = 单卡时价(元) × 8 × 24 × 30 × 0.7 ÷ 10000</code><br>③ <strong>多卡云主机包月价扩倍 × 长协折扣</strong>：天翼云 4×MLU370-S4 等明确多卡配置的云主机（如寒武纪 MLU370-X8 硬编码版）。<br><code style="background:rgba(255,255,255,.06);padding:4px 8px;border-radius:4px;font-size:12px">8卡月租(万) = 多卡云主机包月价(元) ÷ 原卡数 × 8 × 长协折扣(如0.85) ÷ 10000</code><br>以上折算价仅作量级参考，非 8 卡整机成交价，不进入 ROI。</p>
        <p style="margin-top:10px"><strong>价格待补</strong> — 截至当日未找到任何公开 8 卡整机月租价、云价折算基础或可参考的采购价线索。图表中以缺失值展示，每日持续扩源。</p>
      </div>
      </div></details>
    </section>

    <section id="overseas">
      <h2>海外 GPU Cloud 参考</h2>
      <p class="note">海外 GPU Cloud 原始来源多为美元/卡/小时，已统一折算为人民币口径"万元/8卡整机/月"绘图和展示，单卡小时价保留在表格中作为辅助字段；海外月租仍只进入海外参考，不进入国内租赁指数。</p>
      <figure><figcaption>海外 GPU Cloud：统一折算为万元/8卡整机/月，仅供参考</figcaption><div id="chart-overseas" class="chart"></div></figure>
      <details><summary>海外 GPU Cloud 详细表格</summary><div class="details-body">
      {table(overseas_pass, ["GPU 型号", "主数据源", "原始价格", "标准化价格", "单卡小时价（人民币）", "Confidence Score", "校验状态"], headers=["GPU 型号", "主数据源", "原始价格", "标准化价格（万/月）", "单卡小时价（人民币）", "Confidence", "校验状态"] if overseas_pass else None)}
      </div></details>
    </section>

    <section id="audit">
      <h2>Rejected / Review 样本</h2>
      <details><summary>审计追踪表格</summary><div class="details-body">
      <p class="note">以下数据不进入主图、主指数、ROI、历史结论或 AI 总结，只用于审计追踪。每日运行时应优先检索更高置信的新报价；若无新来源，沿用当前主口径样本并保留审计备注。</p>
      {table(domestic_review, [c for c in domestic_review[0].keys() if c not in ("category", "价格更新规则")] if domestic_review else None)}
      </div></details>
    </section>

    <section id="model-benchmark">
      <h2>模型能力评测排行</h2>
      <p class="note">评测数据来自 Artificial Analysis Intelligence Index v4.1（综合 9 项评测），覆盖与 Token 价格表相同的模型。Intelligence Index 越高表示综合智能越强。表格同时列出 SciCode 编程能力（模型级编程 pass@1%，0 = 未评测）。更新频率约 2-3 天/次，以来源标注日期为准。</p>
      <figure><figcaption>AA Intelligence Index 综合智能排行</figcaption><div id="chart-benchmark-intel" class="chart"></div></figure>
      <figure><figcaption>SciCode 编程能力排行（仅已评测模型（AA SciCode，模型级编程 pass@1%））</figcaption><div id="chart-benchmark-coding" class="chart"></div></figure>
      <figure><figcaption>性价比概览（费用/Task 人民币，汇率来自 Frankfurter/ECB）</figcaption><div id="chart-benchmark-cost" class="chart"></div></figure>
      <details><summary>评测详细表格</summary><div class="details-body">
      {table(BENCHMARK_DATA, BENCHMARK_COLUMNS)}
      </div></details>
    </section>

    <section id="token">
      <h2>Token 价格</h2>
      <p class="note">Token 表按"厂商 + 主流模型"覆盖，官方价来自厂商官网、官方文档或云平台官方计费页；三方价拆分为海外三方与境内三方，精确项不可得时以同系列或近似参考补齐并在来源列标注。<br><b>同价原则：</b>当官方价与三方价完全相等时，通常系第三方同步官方定价、同名模型当前标价一致，或参考价巧合重合；不等同于市场溢价或折扣缺失。</p>
      <figure><figcaption>Token 输入价：官方 vs 海外三方 vs 境内三方</figcaption><div id="chart-token-input" class="chart"></div></figure>
      <figure><figcaption>Token 输出价：官方 vs 海外三方 vs 境内三方</figcaption><div id="chart-token-output" class="chart"></div></figure>
      <figure><figcaption>三方输入价差：境内三方 - 海外三方</figcaption><div id="chart-token-third-diff" class="chart"></div></figure>
      <figure><figcaption>官方与境内三方输入价差</figcaption><div id="chart-token-official-domestic-diff" class="chart"></div></figure>
      <details><summary>Token 价格详细表格</summary><div class="details-body">
      {table(TOKEN_DATA, TOKEN_COLUMNS)}
      </div></details>
    </section>

    <section id="profit">
      <h2>利润测算</h2>
      <figure><figcaption>毛回本参考（按回本周期排序）</figcaption><div id="chart-profit-payback" class="chart"></div></figure>
      <details><summary>采购价覆盖 + 毛回本详细表格</summary><div class="details-body">
      <p class="note">利润测算覆盖范围与国内算力租赁指数保持一致。采购价按公开招投标/框架协议、三方渠道、自媒体线索和采购价估算分层；本期先展示月租收入 ÷ 采购价中位数和毛回本月数，不含电力、机柜、网络、维保、资金成本、税费和空置率。凡租赁价或采购价仍为 REVIEW/估算口径的样本，仅作参考测算，不进入方向性 ROI 结论。</p>
      <h3>采购价覆盖</h3>
      {table(PROCUREMENT)}
      <h3>毛回本参考</h3>
      {table(GPU_PROFIT)}
      </div></details>
    </section>

    <section id="cmis-index">
      <h2>CMIS 价格指数</h2>
      <p class="muted">借鉴 Silicon Data 指数化思路 · 每型号一个标准化基准价 · 7 日趋势追踪</p>

      <h3 style="margin-top:24px">国内 GPU 租赁指数（万元/8卡整机/月）</h3>
      <div class="index-grid">
        {_index_cn_cards}
      </div>

      <h3 style="margin-top:24px">海外 GPU Cloud 指数（美元/卡/小时）</h3>
      <div class="index-grid">
        {_index_us_cards}
      </div>

      <h3 style="margin-top:24px">LLM Token 价格指数</h3>
      <div class="index-grid">
        {_token_idx_html}
      </div>

      {_segment_spread_html}
      {_index_coverage_html}

      <details style="margin-top:16px"><summary>指数方法论说明</summary><div class="details-body">
        {_methodology_html}
      </div></details>
    </section>

    <section id="data-quality">
      <h2>数据质量监控</h2>
      <div class="quality-overview">
        <div class="quality-score" style="border-left: 4px solid {DATA_QUALITY['grade_color']}">
          <div class="score-number" style="color:{DATA_QUALITY['grade_color']}">{DATA_QUALITY['score']}</div>
          <div class="score-label">数据新鲜度评分 · {DATA_QUALITY['grade_label']}（{DATA_QUALITY['grade']}）</div>
          <div class="score-detail">汇率：{DATA_QUALITY['fx_rate']} · 来源：{DATA_QUALITY['fx_source']}{_fx_time_str}</div>
        </div>
      </div>
      <div class="quality-grid">
        <div class="quality-card">
          <div class="qc-title">Token 价格</div>
          <div class="qc-metric">覆盖模型：<strong>{DATA_QUALITY['token']['total']}</strong></div>
          <div class="qc-metric">PASS：<span style="color:#22c55e">{DATA_QUALITY['token']['pass']}</span> / REVIEW：<span style="color:#f97316">{DATA_QUALITY['token']['review']}</span></div>
          <div class="qc-metric">海外三方价：{DATA_QUALITY['token']['overseas_ok']}/{DATA_QUALITY['token']['total']}</div>
          <div class="qc-metric">境内三方价：{DATA_QUALITY['token']['domestic_ok']}/{DATA_QUALITY['token']['total']}</div>
          <div class="qc-tag {_token_tag_class}">{_token_tag_text}</div>
        </div>
        <div class="quality-card">
          <div class="qc-title">国内 GPU 租赁</div>
          <div class="qc-metric">覆盖型号：<strong>{DATA_QUALITY['gpu_domestic']['total']}</strong></div>
          <div class="qc-metric">PASS：<span style="color:#22c55e">{DATA_QUALITY['gpu_domestic']['pass']}</span> / REVIEW：<span style="color:#f97316">{DATA_QUALITY['gpu_domestic']['review']}</span></div>
          <div class="qc-metric">价格待补：<span style="color:#ff7a90">{DATA_QUALITY['gpu_domestic']['missing']}</span></div>
          <div class="qc-metric">战略卡待补：{DATA_QUALITY['gpu_domestic']['strategic_missing']}</div>
          <div class="qc-tag tag-partial">多源采集 + 锚点</div>
        </div>
        <div class="quality-card">
          <div class="qc-title">海外 GPU Cloud</div>
          <div class="qc-metric">覆盖型号：<strong>{DATA_QUALITY['gpu_overseas']['total']}</strong></div>
          <div class="qc-metric">PASS：<span style="color:#22c55e">{DATA_QUALITY['gpu_overseas']['pass']}</span></div>
          <div class="qc-metric">主源：RunPod / Lambda / Vast.ai</div>
          <div class="qc-tag tag-partial">锚点 + 交叉验证</div>
        </div>
        <div class="quality-card">
          <div class="qc-title">模型评测</div>
          <div class="qc-metric">覆盖模型：<strong>{DATA_QUALITY['benchmark']['total']}</strong></div>
          <div class="qc-metric">有 Intelligence：<span style="color:#22c55e">{DATA_QUALITY['benchmark']['has_intel']}</span></div>
          <div class="qc-metric">有 SciCode：{DATA_QUALITY['benchmark']['has_scicode']}</div>
          <div class="qc-metric">来源：Artificial Analysis</div>
          <div class="qc-tag tag-static">Fallback 数据</div>
        </div>
      </div>
      <details><summary>评分规则说明</summary><div class="details-body">
        <p class="note">数据新鲜度评分基于以下维度计算（满分 100）：</p>
        <ul class="note">
          <li>Token 价格：每有 1 个 REVIEW 状态模型扣 1 分</li>
          <li>国内 GPU 租赁：每缺 1 个 PASS 型号扣 2 分</li>
          <li>国产战略关注卡：每缺 1 个 PASS 扣 5 分</li>
          <li>汇率使用 fallback 值扣 10 分（carry-forward 扣 3 分）</li>
          <li>未使用动态 API 发现扣 5 分</li>
        </ul>
        <p class="note">等级划分：A（≥85 优秀）· B（≥70 良好）· C（≥55 一般）· D（&lt;55 待改进）</p>
        <p class="note" style="margin-top:8px;color:var(--muted)">借鉴开源项目：价格变动追踪（LLM Price Index）· 原始响应缓存（LLM Price Index raw/）· 过期数据标记（gpu-rental-prices）· 多维度评分（Smart DQMS）</p>
      </div></details>
    </section>

    <section id="price-changes">
      <h2>价格变动追踪</h2>
      <p class="muted">借鉴 LLM Price Index 做法：仅在价格实际变动时写入日志（append-only），价格历史不可回补。</p>
      {_change_summary_html}
    </section>

    <section id="sources">
      <h2>数据源与口径</h2>
      <ol>{source_list()}</ol>
    </section>

    <section id="ai-summary">
      <h2>AI 总结</h2>
      <div class="panel">
        <p>本期国内服务器价格覆盖继续扩大：H100 80G 约 7.6 万元/8卡整机/月，A100 80G 约 3.15-3.8 万元/月，H20 141GB 约 4.8 万元/月，RTX 5090 约 1.2 万元/月，RTX 4090 约 0.68-0.88 万元/月，昇腾 910C 行业均价约 6.2 万元/月。昇腾 910B、寒武纪 MLU370-X8、海光 DCU K100、壁仞 BR100、摩尔线程 MTT S4000已作为国产战略关注卡进入国内指数表和柱状图；寒武纪使用天翼云实例折算口径，海光/壁仞/摩尔线程使用单卡云价×8折算展示，均不进入 ROI。</p>
      </div>
    </section>

    <footer>
      <p class="muted">CMIS Daily {REPORT_VERSION} | Prompt {PROMPT_VERSION} | Freeze {FREEZE_LABEL}</p>
      <p class="muted" style="margin-top:8px;font-size:12px">© Gavin YszY · 算力市场情报日报</p>
    </footer>
  </main>
  <script src="{relative_prefix}_shared/js/echarts.min.js"></script>
  <script src="{relative_prefix}assets/charts.js?v={ASSET_VERSION}-{REPORT_VERSION}"></script>
</body>
</html>"""


def render_mobile_html(relative_prefix: str = "./", desktop_href: str = "latest.html") -> str:
    metrics = "\n".join(
        f'<article class="metric"><span>{a}</span><strong>{b}</strong><small>{c}</small></article>'
        for a, b, c in main_metrics()
    )
    domestic_index_rows = [r for r in DOMESTIC_RENTAL if domestic_index_status(r)]
    overseas_pass = [r for r in OVERSEAS_RENTAL if r["校验状态"] == "PASS"]
    domestic_review = [r for r in DOMESTIC_RENTAL if not domestic_index_status(r)]
    return f"""<!-- Generated by Trae Work -->
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title>全球算力市场情报日报 · 手机版 - {DATE}</title>
  <style>
    :root{{--bg:#07111f;--bg2:#101b2d;--ink:#ecf4ff;--muted:#9eb0c7;--rule:#23344f;--accent:#68e1fd;--accent2:#f7c76b;--bad:#ff7a90;--good:#74e0a3;}}
    *{{box-sizing:border-box}}
    html{{scroll-behavior:smooth}}
    body{{margin:0;background:linear-gradient(180deg,#07111f 0%,#0b1424 45%,#07111f 100%);color:var(--ink);font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;line-height:1.55;-webkit-text-size-adjust:100%}}
    a{{color:var(--accent);text-decoration:none}}
    .mobile-page{{width:min(100%,520px);margin:0 auto;padding:env(safe-area-inset-top) 8px 76px}}
    .hero{{position:sticky;top:0;z-index:10;margin:0 -8px 18px;padding:18px 8px 14px;background:linear-gradient(180deg,rgba(7,17,31,.98),rgba(7,17,31,.88));backdrop-filter:blur(12px);border-bottom:1px solid var(--rule)}}
    .eyebrow{{font-size:11px;color:var(--accent2);letter-spacing:.08em;text-transform:uppercase}}
    h1{{font-size:28px;line-height:1.08;margin:8px 0 8px;letter-spacing:-.03em}}
    h2{{font-size:20px;margin:26px 0 10px;border-left:3px solid var(--accent);padding-left:10px}}
    h3{{font-size:16px;margin:0}}
    p{{margin:8px 0;color:#dce8f8}} .note,small{{color:var(--muted)}}
    .desktop-link{{display:inline-flex;margin-top:8px;padding:6px 10px;border:1px solid var(--rule);border-radius:999px;background:rgba(255,255,255,.04);font-size:12px}}
    .metrics{{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:16px 0}}
    .metric,.m-card,figure,details{{background:linear-gradient(180deg,rgba(255,255,255,.07),rgba(255,255,255,.025));border:1px solid var(--rule);border-radius:18px;box-shadow:0 12px 36px rgba(0,0,0,.22)}}
    .metric{{padding:12px}} .metric span,.metric small{{display:block;color:var(--muted);font-size:11px}} .metric strong{{display:block;color:var(--accent);font-size:22px;margin:4px 0}}
    .m-card{{padding:14px;margin:10px 0;border:1px solid rgba(255,255,255,.08);box-shadow:0 8px 24px rgba(0,0,0,.28)}} .m-card.compact{{padding:12px}}
    .m-card-head{{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;margin-bottom:8px}}
    .m-card-head span,.status{{white-space:nowrap;border:1px solid rgba(255,255,255,.12);border-radius:999px;padding:4px 10px;font-size:11px;color:var(--muted);background:rgba(255,255,255,.04)}}
    .status.ok{{color:var(--good);border-color:rgba(116,224,163,.45);background:rgba(116,224,163,.08)}} .status.warn{{color:var(--accent2);border-color:rgba(247,199,107,.45);background:rgba(247,199,107,.08)}}
    .m-price{{font-size:30px;color:var(--accent);font-weight:800;letter-spacing:-.03em}} .m-price em{{display:block;font-size:11px;font-style:normal;color:var(--muted);font-weight:500;letter-spacing:0}}
    .pill-row{{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}}
    .pill{{display:inline-flex;gap:5px;align-items:center;padding:5px 10px;border:1px solid rgba(255,255,255,.08);border-radius:999px;background:rgba(255,255,255,.045);font-size:11px;color:var(--ink)}}
    .pill b{{color:var(--muted);font-weight:600}}
    .pill.payback-ok{{border-color:rgba(116,224,163,.45);background:rgba(116,224,163,.1);color:var(--good)}}
    .pill.payback-na{{border-color:rgba(247,115,115,.45);background:rgba(247,115,115,.1);color:#f87171}}
    figure{{padding:8px 0;margin:12px 0 18px}} figcaption{{font-size:13px;color:var(--accent2);font-weight:650;margin-bottom:8px;padding:0 8px}}
    .chart{{width:100%;min-height:320px}} #chart-domestic-main,#chart-overseas{{min-height:380px}} #chart-token-input,#chart-token-output,#chart-token-third-diff,#chart-token-official-domestic-diff{{min-height:600px}} #chart-profit-payback{{min-height:300px}}
    details{{padding:0;margin:10px 0}} summary{{cursor:pointer;padding:14px;font-weight:700;color:var(--accent2)}} details[open] summary{{border-bottom:1px solid var(--rule)}}
    .details-body{{padding:8px 12px 12px}}
    .quick-nav{{position:fixed;left:0;right:0;bottom:0;z-index:20;display:flex;gap:6px;overflow:auto;padding:8px 12px calc(8px + env(safe-area-inset-bottom));background:rgba(7,17,31,.95);border-top:1px solid var(--rule);backdrop-filter:blur(12px)}}
    .quick-nav a{{flex:0 0 auto;padding:7px 10px;border:1px solid var(--rule);border-radius:999px;background:var(--bg2);font-size:12px;color:var(--ink)}}
    .missing{{color:var(--bad);font-weight:700}}
  </style>
</head>
<body>
  <main class="mobile-page">
    <header class="hero">
      <div class="eyebrow">CMIS Daily · Mobile</div>
      <h1>全球算力市场情报日报</h1>
      <p class="note">日期：{DATE}｜Freeze：{FREEZE_LABEL}｜版本：{REPORT_VERSION}</p>
      <a class="desktop-link" href="{desktop_href}?desktop=1">切换电脑版</a>
    </header>

    <section class="metrics">{metrics}</section>

    <section id="summary">
      <h2>今日结论</h2>
      <article class="m-card">
        {market_summary_html()}
      </article>
    </section>

    <section id="m-index">
      <h2>CMIS 价格指数</h2>
      <p class="note" style="font-size:12px;margin-top:-4px">每型号标准化基准价 · 7 日趋势追踪</p>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px">
        {_mobile_index_cards}
      </div>
      {_mobile_token_index}

      <h3 style="margin-top:14px;font-size:15px">海外 GPU Cloud 指数（USD/卡/小时）</h3>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px">
        {_mobile_us_cards}
      </div>
      {_mobile_coverage_html}
      <details style="margin-top:8px"><summary>指数方法论</summary><div class="details-body">
        <p class="note" style="font-size:12px">CMIS 指数借鉴 Silicon Data 思路：基于多源数据聚合，取通过校验的标准化价格作为指数值；同型号多源时按置信度加权平均。海外读数按 NeoCloud / Hyperscaler 分段标注。7 日 / 30 日涨跌幅基于历史快照对比。完整方法论见仓库 <code>prompts/methodology.md</code>。</p>
      </div></details>
    </section>

    <section id="domestic">
      <h2>国内租赁指数</h2>
      <figure><figcaption>国内指数：手机端横向条形图</figcaption><div id="chart-domestic-main" class="chart"></div></figure>
      <details><summary>国内租赁卡片</summary><div class="details-body">{mobile_gpu_cards(domestic_index_rows)}</div></details>
    </section>

    <section id="overseas">
      <h2>海外 GPU Cloud</h2>
      <figure><figcaption>海外参考：统一折算万元/8卡整机/月</figcaption><div id="chart-overseas" class="chart"></div></figure>
      <details><summary>海外参考卡片</summary><div class="details-body">{mobile_overseas_cards(overseas_pass)}</div></details>
    </section>

    <h2>模型能力评测</h2>
    <p class="note">AA Intelligence Index v4.1 综合智能排行 + SciCode 编程能力排行。</p>
    <figure><figcaption>AA Intelligence Index 综合智能排行</figcaption><div id="chart-benchmark-intel" class="chart"></div></figure>
    <figure><figcaption>SciCode 编程能力排行（仅已评测模型（AA SciCode，模型级编程 pass@1%））</figcaption><div id="chart-benchmark-coding" class="chart"></div></figure>
    <figure><figcaption>性价比概览（¥/Task）</figcaption><div id="chart-benchmark-cost" class="chart"></div></figure>
    <details><summary>评测排行卡片</summary><div class="details-body">{mobile_benchmark_cards(BENCHMARK_DATA)}</div></details>

    <section id="token">
      <h2>Token 价格</h2>
      <figure><figcaption>Token 输入价：官方 vs 海外三方 vs 境内三方</figcaption><div id="chart-token-input" class="chart"></div></figure>
      <figure><figcaption>Token 输出价：官方 vs 海外三方 vs 境内三方</figcaption><div id="chart-token-output" class="chart"></div></figure>
      <figure><figcaption>三方输入价差：境内三方 - 海外三方</figcaption><div id="chart-token-third-diff" class="chart"></div></figure>
      <details><summary>模型价格卡片</summary><div class="details-body">{mobile_token_cards(TOKEN_DATA)}</div></details>
    </section>

    <section id="profit">
      <h2>利润测算</h2>
      <figure><figcaption>毛回本参考</figcaption><div id="chart-profit-payback" class="chart"></div></figure>
      <details><summary>详细数据卡片</summary><div class="details-body">{mobile_profit_cards(GPU_PROFIT)}</div></details>
    </section>

    <section id="audit">
      <h2>异常与待复核</h2>
      <details><summary>Rejected / Review 样本（{len(domestic_review)} 条）</summary><div class="details-body">{mobile_gpu_cards(domestic_review)}</div></details>
    </section>
    <section id="m-quality">
      <h2>数据质量 & 变动追踪</h2>
      <div class="m-quality-box" style="border-left:4px solid {DATA_QUALITY['grade_color']};padding:10px 14px;margin:8px 0;background:var(--card-bg);border-radius:8px">
        <div style="font-size:28px;font-weight:700;color:{DATA_QUALITY['grade_color']}">{DATA_QUALITY['score']}</div>
        <div style="font-size:13px;color:var(--text)">数据新鲜度评分 · {DATA_QUALITY['grade_label']}（{DATA_QUALITY['grade']}）</div>
        <div style="font-size:11px;color:var(--muted);margin-top:4px">汇率：{DATA_QUALITY['fx_rate']} · {_token_tag_text}</div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0">
        <div style="padding:8px;background:var(--card-bg);border-radius:6px;text-align:center">
          <div style="font-size:11px;color:var(--muted)">Token</div>
          <div style="font-size:16px;font-weight:600">{DATA_QUALITY['token']['pass']}/{DATA_QUALITY['token']['total']}</div>
          <div style="font-size:10px;color:#22c55e">PASS</div>
        </div>
        <div style="padding:8px;background:var(--card-bg);border-radius:6px;text-align:center">
          <div style="font-size:11px;color:var(--muted)">国内 GPU</div>
          <div style="font-size:16px;font-weight:600">{DATA_QUALITY['gpu_domestic']['pass']}/{DATA_QUALITY['gpu_domestic']['total']}</div>
          <div style="font-size:10px;color:#f97316">PASS</div>
        </div>
      </div>
      {_change_summary_html}
    </section>
    <footer style="text-align:center;padding:20px 0 8px;font-size:11px;color:var(--muted)">
      © Gavin YszY · 算力市场情报日报
    </footer>
  </main>
  <nav class="quick-nav">
    <a href="#summary">结论</a><a href="#m-index">指数</a><a href="#domestic">国内</a><a href="#overseas">海外</a><a href="#token">Token</a><a href="#profit">利润</a><a href="#audit">审计</a><a href="#m-quality">质量</a>
  </nav>
  <script src="{relative_prefix}_shared/js/echarts.min.js"></script>
  <script src="{relative_prefix}assets/charts.js?v={ASSET_VERSION}-{REPORT_VERSION}"></script>
</body>
</html>"""


def write_charts():
    domestic_chart_rows = [r for r in DOMESTIC_RENTAL if domestic_index_status(r)]
    overseas_pass = [r for r in OVERSEAS_RENTAL if r["校验状态"] == "PASS"]
    validate_token_completeness()
    chart_tokens = TOKEN_DATA
    def token_label(row: dict) -> str:
        return f'{row["厂商"]}\\n{row["模型"]}'
    def diff(a, b):
        return None if a is None or b is None else round(a - b, 2)
    def domestic_chart_tag(row: dict) -> str:
        if row["GPU 型号"] in STRATEGIC_DOMESTIC_GPUS and row["标准化价格"] is None:
            return "价格待补"
        kind = row.get("价格口径", "")
        if "云价折算" in kind or "单卡云价" in kind:
            return "云折"
        if row["GPU 型号"] in STRATEGIC_DOMESTIC_GPUS and not pass_status(row):
            return "低置信观察"
        return row.get("国内月租/海外月租")
    def domestic_chart_kind(row: dict) -> str:
        if row["标准化价格"] is None:
            return "价格待补"
        kind = row.get("价格口径", "")
        if "云价折算" in kind:
            return "云价折算"
        if "低置信" in kind or (row["GPU 型号"] in STRATEGIC_DOMESTIC_GPUS and not pass_status(row)):
            return "低置信观察"
        return "公开成交/主口径价"

    def _domestic_chart_value(row: dict) -> float:
        """柱状图数值：直接用标准化价格"""
        primary = row["标准化价格"]
        if primary is not None and primary > 0:
            return primary
        return 0

    data = {
        "domesticLabels": [r["GPU 型号"] for r in domestic_chart_rows],
        "domesticValues": [_domestic_chart_value(r) for r in domestic_chart_rows],
        "domesticRatios": [domestic_chart_tag(r) for r in domestic_chart_rows],
        "domesticKinds": [domestic_chart_kind(r) for r in domestic_chart_rows],
        "overseasLabels": [r["GPU 型号"] for r in overseas_pass],
        "overseasValues": [r["标准化价格"] for r in overseas_pass],
        "tokenLabels": [token_label(r) for r in chart_tokens],
        "tokenOfficialIn": [r.get("_official_in_cny") for r in chart_tokens],
        "tokenOverseasIn": [r.get("_overseas_in_cny") for r in chart_tokens],
        "tokenDomesticIn": [r.get("_domestic_in_cny") for r in chart_tokens],
        "tokenOfficialOut": [r.get("_official_out_cny") for r in chart_tokens],
        "tokenOverseasOut": [r.get("_overseas_out_cny") for r in chart_tokens],
        "tokenDomesticOut": [r.get("_domestic_out_cny") for r in chart_tokens],
        "tokenThirdDiff": [diff(r.get("_domestic_in_cny"), r.get("_overseas_in_cny")) for r in chart_tokens],
        "tokenOfficialDomesticDiff": [diff(r.get("_official_in_cny"), r.get("_domestic_in_cny")) for r in chart_tokens],
    }

    # Benchmark 评测图表数据（按 Intelligence Index 从高到低排序）
    _bench_sorted = sorted(BENCHMARK_DATA, key=lambda r: r.get("AA Intelligence Index", 0) or 0, reverse=True)
    _bench_sorted = [r for r in _bench_sorted if (r.get("AA Intelligence Index", 0) or 0) > 0]  # 过滤无数据项
    data["benchmarkLabels"] = [r.get("模型", "") for r in _bench_sorted]
    data["benchmarkIntel"] = [r.get("AA Intelligence Index", 0) or 0 for r in _bench_sorted]
    data["benchmarkCost"] = [r.get("Cost per Task (USD)", 0) or 0 for r in _bench_sorted]
    data["benchmarkSpeed"] = [r.get("Output Speed (t/s)", 0) or 0 for r in _bench_sorted]
    data["benchmarkElo"] = [r.get("GDPval-AA v2 Elo", 0) or 0 for r in _bench_sorted]

    # SciCode 编程能力（仅筛选有数据的模型）
    _coding_sorted = sorted(
        [r for r in BENCHMARK_DATA if (r.get("SciCode 编程能力 (%)", 0) or 0) > 0],
        key=lambda r: r.get("SciCode 编程能力 (%)", 0),
        reverse=True,
    )
    data["benchmarkCodingLabels"] = [r.get("模型", "") for r in _coding_sorted]
    data["benchmarkCodingAgent"] = [r.get("SciCode 编程能力 (%)", 0) or 0 for r in _coding_sorted]

    # 毛回本数据（按回本月数从短到长排序）
    _profit_sorted = sorted(
        [r for r in GPU_PROFIT if r.get("毛回本（月）") is not None and r["毛回本（月）"] > 0],
        key=lambda r: r["毛回本（月）"],
    )
    data["profitLabels"] = [r["GPU 型号"] for r in _profit_sorted]
    data["profitPayback"] = [r["毛回本（月）"] for r in _profit_sorted]
    data["profitYield"] = [r.get("月租/采购价中位数") for r in _profit_sorted]
    data["profitRoiStatus"] = [r["ROI 状态"] for r in _profit_sorted]

    FX_RATE, FX_RATE_SRC, FX_RATE_AT = _load_fx_rate()
    FX_RATE = round(FX_RATE, 4)
    SNAPSHOT["fx_rate"] = FX_RATE
    SNAPSHOT["fx_rate_source"] = FX_RATE_SRC
    SNAPSHOT["fx_rate_fetched_at"] = FX_RATE_AT
    # 同步更新 DATA_QUALITY 中的汇率信息（确保与图表使用的汇率一致）
    DATA_QUALITY["fx_rate"] = FX_RATE
    DATA_QUALITY["fx_source"] = FX_RATE_SRC
    DATA_QUALITY["fx_fetched_at"] = FX_RATE_AT
    DATA_QUALITY["fx_status"] = "realtime" if FX_RATE_AT else ("fallback" if "fallback" in FX_RATE_SRC else "cached")

    js = f"""(function(){{
  var DATA = {json.dumps(data, ensure_ascii=False)};
  var style = getComputedStyle(document.documentElement);
  var accent = style.getPropertyValue('--accent').trim();
  var accent2 = style.getPropertyValue('--accent2').trim();
  var ink = style.getPropertyValue('--ink').trim();
  var muted = style.getPropertyValue('--muted').trim();
  var rule = style.getPropertyValue('--rule').trim();
  var bg2 = style.getPropertyValue('--bg2').trim();
  function init(id, option) {{
    var el = document.getElementById(id);
    if (!el || !window.echarts) return;
    var c = echarts.init(el, undefined, {{renderer:'svg'}});
    c.setOption(option);
    window.addEventListener('resize', function(){{c.resize();}});
  }}
  var domesticPalette = {{
    '公开成交/主口径价': '#22c55e',
    '低置信观察': '#f97316',
    '云价折算': '#a78bfa',
    '价格待补': '#64748b'
  }};
  function legendForKinds(kinds) {{
    if (!kinds) return undefined;
    var seen = {{}};
    return kinds.filter(function(k){{ if (seen[k]) return false; seen[k] = true; return true; }});
  }}
  function formatBarLabel(p, ratios) {{
    if (p.value === null || p.value === undefined || p.value === '') return '';
    var rawRatio = ratios && ratios[p.dataIndex] ? ratios[p.dataIndex] : '';
    if (isMobile) {{
      var short = '';
      if (rawRatio === '价格待补') short = '待补';
      else if (rawRatio === '海外缺口') short = '缺口';
      else if (rawRatio && String(rawRatio).indexOf('%') >= 0) short = rawRatio.replace('海外', '');
      else if (rawRatio) short = rawRatio.substring(0, 2);
      return short ? (p.value + '万·' + short) : (p.value + '万');
    }}
    var tagMap = {{'海外缺口':'缺口','云折':'云折','低置信观察':'低置信','价格待补':'待补'}};
    var tag = tagMap[rawRatio] || (rawRatio && String(rawRatio).indexOf('%') >= 0 ? rawRatio : '');
    return tag ? (p.value + '\\n' + tag) : String(p.value);
  }}
  var isMobile = window.innerWidth <= 768;
  function bar(id, labels, values, name, color, ratios, kinds) {{
    var positiveValues = values.filter(function(v){{return v > 0;}});
    var maxVal = positiveValues.length > 0 ? Math.max.apply(null, positiveValues) : 1;
    var yMax = maxVal > 0 ? Math.ceil((maxVal * 1.3) / 5) * 5 : undefined;
    var seriesData = values.map(function(v, i) {{
      var kind = kinds && kinds[i] ? kinds[i] : '';
      var radius = isMobile ? [0,6,6,0] : [6,6,0,0];
      return {{value:v, itemStyle:{{color:domesticPalette[kind] || color, borderRadius:radius}}}};
    }});
    var series = [];
    var legend = legendForKinds(kinds);
    var labelPos = isMobile ? 'right' : 'top';
    if (legend) {{
      series = legend.map(function(kind) {{
        return {{name:kind,type:'bar',data:seriesData.map(function(d, i){{return kinds[i] === kind ? d : null;}}),barGap:'-100%',label:{{show:true,position:labelPos,color:ink,fontSize:isMobile?11:12,formatter:function(p){{return formatBarLabel(p, ratios);}}}},itemStyle:{{borderRadius:isMobile?[0,6,6,0]:[6,6,0,0]}}}};
      }});
    }} else {{
      series = [{{type:'bar',data:seriesData,label:{{show:true,position:labelPos,color:ink,fontSize:isMobile?11:12,formatter:function(p){{
        return formatBarLabel(p, ratios);
      }}}},itemStyle:{{borderRadius:isMobile?[0,6,6,0]:[6,6,0,0]}}}}];
    }}
    if (isMobile) {{
      init(id, {{
        animation:false,
        color:legend ? legend.map(function(k){{return domesticPalette[k] || color;}}) : [color],
        tooltip:{{trigger:'axis', appendToBody:true}},
        legend:legend ? {{top:0,textStyle:{{color:muted}}}} : undefined,
        grid:{{left:2,right:65,top:legend?62:36,bottom:20,containLabel:true}},
        yAxis:{{type:'category',data:labels,axisLabel:{{color:muted,interval:0,fontSize:10,width:70,overflow:'truncate',align:'right'}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}},inverse:true}},
        xAxis:{{type:'value',name:'',max:yMax,axisLabel:{{color:muted,fontSize:10}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:series
      }});
    }} else {{
      init(id, {{
        animation:false,
        color:legend ? legend.map(function(k){{return domesticPalette[k] || color;}}) : [color],
        tooltip:{{trigger:'axis', appendToBody:true}},
        legend:legend ? {{top:0,textStyle:{{color:muted}}}} : undefined,
        grid:{{left:70,right:40,top:legend ? 80 : 52,bottom:100,containLabel:true}},
        xAxis:{{type:'category',data:labels,axisLabel:{{color:muted,interval:0,rotate:35,fontSize:11}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}}}},
        yAxis:{{type:'value',name:name,max:yMax,nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:series
      }});
    }}
  }}
  function tokenGrouped(id, labels, series, yName) {{
    var s = series.map(function(s){{return {{name:s.name,type:'bar',data:s.data,label:{{show:false}},itemStyle:{{borderRadius:isMobile?[0,4,4,0]:[4,4,0,0]}}}};}});
    if (isMobile) {{
      init(id, {{
        animation:false,
        color:[accent, accent2, muted],
        tooltip:{{trigger:'axis', appendToBody:true}},
        legend:{{top:0,textStyle:{{color:muted}}}},
        grid:{{left:2,right:65,top:50,bottom:28,containLabel:true}},
        yAxis:{{type:'category',data:labels,axisLabel:{{color:muted,interval:0,fontSize:10,width:70,overflow:'truncate',align:'right'}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}},inverse:true}},
        xAxis:{{type:'value',name:'',axisLabel:{{color:muted,fontSize:10}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:s
      }});
    }} else {{
      init(id, {{
        animation:false,
        color:[accent, accent2, muted],
        tooltip:{{trigger:'axis', appendToBody:true}},
        legend:{{top:0,textStyle:{{color:muted}}}},
        grid:{{left:70,right:30,top:56,bottom:120,containLabel:true}},
        xAxis:{{type:'category',data:labels,axisLabel:{{color:muted,interval:0,rotate:35}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}}}},
        yAxis:{{type:'value',name:yName,nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:s
      }});
    }}
  }}
  function diffBar(id, labels, values, name) {{
    if (isMobile) {{
      init(id, {{
        animation:false,
        tooltip:{{trigger:'axis', appendToBody:true}},
        grid:{{left:2,right:65,top:40,bottom:28,containLabel:true}},
        yAxis:{{type:'category',data:labels,axisLabel:{{color:muted,interval:0,fontSize:10,width:70,overflow:'truncate',align:'right'}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}},inverse:true}},
        xAxis:{{type:'value',name:'',axisLabel:{{color:muted,fontSize:10}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[{{name:name,type:'bar',data:values,itemStyle:{{borderRadius:[0,4,4,0],color:function(p){{return p.value >= 0 ? accent : accent2;}}}},label:{{show:true,position:'right',color:ink,fontSize:10,formatter:function(p){{return p.value === undefined ? '' : p.value;}}}}}}]
      }});
    }} else {{
      init(id, {{
        animation:false,
        tooltip:{{trigger:'axis', appendToBody:true}},
        grid:{{left:70,right:30,top:44,bottom:120,containLabel:true}},
        xAxis:{{type:'category',data:labels,axisLabel:{{color:muted,interval:0,rotate:35}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}}}},
        yAxis:{{type:'value',name:'元/百万Token',nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[{{name:name,type:'bar',data:values,itemStyle:{{borderRadius:[4,4,0,0],color:function(p){{return p.value >= 0 ? accent : accent2;}}}},label:{{show:true,position:'top',color:ink,formatter:function(p){{return p.value === undefined ? '' : p.value;}}}}}}]
      }});
    }}
  }}
  bar('chart-domestic-main', DATA.domesticLabels, DATA.domesticValues, '万元/8卡整机/月', accent, DATA.domesticRatios, DATA.domesticKinds);
  bar('chart-overseas', DATA.overseasLabels, DATA.overseasValues, '万元/8卡整机/月', accent2);
  tokenGrouped('chart-token-input', DATA.tokenLabels, [
    {{name:'官方输入价', data:DATA.tokenOfficialIn}},
    {{name:'海外三方输入价', data:DATA.tokenOverseasIn}},
    {{name:'境内三方输入价', data:DATA.tokenDomesticIn}}
  ], '元/百万Token');
  tokenGrouped('chart-token-output', DATA.tokenLabels, [
    {{name:'官方输出价', data:DATA.tokenOfficialOut}},
    {{name:'海外三方输出价', data:DATA.tokenOverseasOut}},
    {{name:'境内三方输出价', data:DATA.tokenDomesticOut}}
  ], '元/百万Token');
  diffBar('chart-token-third-diff', DATA.tokenLabels, DATA.tokenThirdDiff, '境内三方 - 海外三方');
  diffBar('chart-token-official-domestic-diff', DATA.tokenLabels, DATA.tokenOfficialDomesticDiff, '官方 - 境内三方');
  // === 模型能力评测排行图表 ===
  // 图1: 柱状图 - Intelligence Index 综合智能排行（单系列）
  (function(){{
    if (!DATA.benchmarkLabels || !DATA.benchmarkLabels.length) return;
    var bLabels = DATA.benchmarkLabels;
    var bIntel = DATA.benchmarkIntel;
    var bIntelMax = Math.max.apply(null, bIntel) || 1;
    if (isMobile) {{
      init('chart-benchmark-intel', {{
        animation:false,
        color:[accent],
        tooltip:{{trigger:'axis', appendToBody:true}},
        grid:{{left:2,right:45,top:20,bottom:20,containLabel:true}},
        yAxis:{{type:'category',data:bLabels,axisLabel:{{color:muted,interval:0,fontSize:9,width:65,overflow:'truncate',align:'right'}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}},inverse:true}},
        xAxis:{{type:'value',name:'',max:Math.ceil(bIntelMax*1.15),axisLabel:{{color:muted,fontSize:9}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[
          {{name:'Intelligence Index',type:'bar',data:bIntel,label:{{show:true,position:'right',color:ink,fontSize:9}},itemStyle:{{borderRadius:[0,4,4,0]}}}}
        ]
      }});
    }} else {{
      init('chart-benchmark-intel', {{
        animation:false,
        color:[accent],
        tooltip:{{trigger:'axis', appendToBody:true}},
        grid:{{left:70,right:30,top:30,bottom:80,containLabel:true}},
        xAxis:{{type:'category',data:bLabels,axisLabel:{{color:muted,interval:0,rotate:35,fontSize:11}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}}}},
        yAxis:{{type:'value',name:'分数',max:Math.ceil(bIntelMax*1.15),nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[
          {{name:'Intelligence Index',type:'bar',data:bIntel,label:{{show:true,position:'top',color:ink,fontSize:11}},itemStyle:{{borderRadius:[4,4,0,0]}}}}
        ]
      }});
    }}
  }})();
  // 图2: 柱状图 - SciCode 编程能力排行（仅已评测模型（AA SciCode，模型级编程 pass@1%））
  (function(){{
    if (!DATA.benchmarkCodingLabels || !DATA.benchmarkCodingLabels.length) return;
    var cLabels = DATA.benchmarkCodingLabels;
    var cAgent = DATA.benchmarkCodingAgent;
    var cMax = Math.max.apply(null, cAgent) || 1;
    if (isMobile) {{
      init('chart-benchmark-coding', {{
        animation:false,
        color:[accent2],
        tooltip:{{trigger:'axis', appendToBody:true, formatter:function(p){{return p[0].name + ': ' + p[0].value + '%';}}}},
        grid:{{left:2,right:45,top:20,bottom:20,containLabel:true}},
        yAxis:{{type:'category',data:cLabels,axisLabel:{{color:muted,interval:0,fontSize:9,width:65,overflow:'truncate',align:'right'}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}},inverse:true}},
        xAxis:{{type:'value',name:'%',max:Math.ceil(cMax*1.15),axisLabel:{{color:muted,fontSize:9}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[
          {{name:'SciCode 编程能力',type:'bar',data:cAgent,label:{{show:true,position:'right',color:ink,fontSize:9,formatter:function(p){{return p.value + '%';}}}},itemStyle:{{borderRadius:[0,4,4,0]}}}}
        ]
      }});
    }} else {{
      init('chart-benchmark-coding', {{
        animation:false,
        color:[accent2],
        tooltip:{{trigger:'axis', appendToBody:true, formatter:function(p){{return p[0].name + ': ' + p[0].value + '%';}}}},
        grid:{{left:70,right:30,top:30,bottom:40,containLabel:true}},
        xAxis:{{type:'category',data:cLabels,axisLabel:{{color:muted,interval:0,rotate:25,fontSize:11}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}}}},
        yAxis:{{type:'value',name:'pass@1 %',max:Math.ceil(cMax*1.15),nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[
          {{name:'SciCode 编程能力',type:'bar',data:cAgent,label:{{show:true,position:'top',color:ink,fontSize:11,formatter:function(p){{return p.value + '%';}}}},itemStyle:{{borderRadius:[4,4,0,0]}}}}
        ]
      }});
    }}
  }})();
  // 图3: 散点图 - Cost per Task vs Intelligence（性价比概览，价格已换算为人民币）
  (function(){{
    if (!DATA.benchmarkLabels || !DATA.benchmarkLabels.length) return;
    var USD2CNY = {FX_RATE}; // 动态获取汇率（Frankfurter / ECB，日期：{DATE}）
    var scatterData = [];
    for (var i = 0; i < DATA.benchmarkLabels.length; i++) {{
      var cost = DATA.benchmarkCost[i];
      var intel = DATA.benchmarkIntel[i];
      if (cost > 0 && intel > 0) {{
        scatterData.push({{
          value:[cost * USD2CNY, intel],
          name:DATA.benchmarkLabels[i],
          symbolSize: 12
        }});
      }}
    }}
    if (!scatterData.length) return;
    var xVals = scatterData.map(function(d){{return d.value[0];}});
    var yVals = scatterData.map(function(d){{return d.value[1];}});
    var xMax = Math.ceil(Math.max.apply(null, xVals) * 1.2) || 36;
    var yMax = Math.ceil(Math.max.apply(null, yVals) * 1.15) || 60;
    if (isMobile) {{
      init('chart-benchmark-cost', {{
        animation:false,
        tooltip:{{trigger:'item', appendToBody:true, formatter:function(p){{return p.name + '<br/>费用: ¥' + p.value[0].toFixed(1) + '/Task<br/>Intelligence: ' + p.value[1];}}}},
        grid:{{left:2,right:30,top:40,bottom:20,containLabel:true}},
        xAxis:{{type:'value',name:'¥/Task',max:xMax,nameTextStyle:{{color:muted}},axisLabel:{{color:muted,fontSize:9}},splitLine:{{lineStyle:{{color:rule}}}}}},
        yAxis:{{type:'value',name:'Intel',max:yMax,axisLabel:{{color:muted,fontSize:9}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[{{type:'scatter',data:scatterData,itemStyle:{{color:accent,borderRadius:4,opacity:0.8}},label:{{show:true,position:'top',color:muted,fontSize:8,formatter:function(p){{return p.name;}},rotate:30}}}}]
      }});
    }} else {{
      init('chart-benchmark-cost', {{
        animation:false,
        tooltip:{{trigger:'item', appendToBody:true, formatter:function(p){{return p.name + '<br/>费用: ¥' + p.value[0].toFixed(1) + '/Task<br/>Intelligence: ' + p.value[1];}}}},
        grid:{{left:50,right:30,top:36,bottom:50,containLabel:true}},
        xAxis:{{type:'value',name:'费用/Task（¥，汇率' + USD2CNY.toFixed(2) + '）',max:xMax,nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        yAxis:{{type:'value',name:'Intelligence Index',max:yMax,nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[{{type:'scatter',data:scatterData,itemStyle:{{color:accent2,borderRadius:6,opacity:0.85,borderColor:accent,borderWidth:1}},label:{{show:true,position:'top',color:ink,fontSize:10,formatter:function(p){{return p.name;}}}}}}]
      }});
    }}
  }})();
  // 图4: 柱状图 - 毛回本参考（按回本周期从短到长排序）
  (function(){{
    if (!DATA.profitLabels || !DATA.profitLabels.length) return;
    var pLabels = DATA.profitLabels;
    var pPayback = DATA.profitPayback;
    var pYield = (DATA.profitYield || []).map(function(v){{ return parseFloat(v) || 0; }});
    var pMax = Math.max.apply(null, pPayback) || 1;
    var yMax = Math.max.apply(null, pYield) || 1;
    if (isMobile) {{
      init('chart-profit-payback', {{
        animation:false,
        color:[accent, accent2],
        tooltip:{{trigger:'axis', appendToBody:true, formatter:function(p){{var s=p[0].name;for(var i=0;i<p.length;i++){{s+='<br/>'+p[i].seriesName+': '+p[i].value+(i===0?' 月':'%');}}return s;}}}},
        legend:{{data:['毛回本（月）','月租收益率（%）'],textStyle:{{color:muted,fontSize:9}},top:0,itemWidth:12,itemHeight:8}},
        grid:{{left:2,right:55,top:25,bottom:20,containLabel:true}},
        yAxis:{{type:'category',data:pLabels,axisLabel:{{color:muted,interval:0,fontSize:9,width:55,overflow:'truncate',align:'right'}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}},inverse:true}},
        xAxis:{{type:'value',name:'月',max:Math.ceil(pMax*1.15),axisLabel:{{color:muted,fontSize:9}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[
          {{name:'毛回本（月）',type:'bar',data:pPayback,label:{{show:true,position:'right',color:ink,fontSize:9}},itemStyle:{{borderRadius:[0,4,4,0]}}}},
          {{name:'月租收益率（%）',type:'bar',data:pYield,xAxisIndex:0,label:{{show:false}},itemStyle:{{borderRadius:[0,4,4,0],opacity:0.6}}}}
        ]
      }});
    }} else {{
      init('chart-profit-payback', {{
        animation:false,
        color:[accent, accent2],
        tooltip:{{trigger:'axis', appendToBody:true, formatter:function(p){{var s=p[0].name;for(var i=0;i<p.length;i++){{s+='<br/>'+p[i].seriesName+': '+p[i].value+(i===0?' 月':'%');}}return s;}}}},
        legend:{{data:['毛回本（月）','月租收益率（%）'],textStyle:{{color:muted}},top:0,itemWidth:14,itemHeight:10}},
        grid:{{left:70,right:50,top:40,bottom:50,containLabel:true}},
        xAxis:{{type:'category',data:pLabels,axisLabel:{{color:muted,interval:0,rotate:25,fontSize:11}},axisLine:{{lineStyle:{{color:rule}}}},axisTick:{{show:false}}}},
        yAxis:{{type:'value',name:'月',max:Math.ceil(pMax*1.15),nameTextStyle:{{color:muted}},axisLabel:{{color:muted}},splitLine:{{lineStyle:{{color:rule}}}}}},
        series:[
          {{name:'毛回本（月）',type:'bar',data:pPayback,label:{{show:true,position:'top',color:ink,fontSize:11}},itemStyle:{{borderRadius:[4,4,0,0]}}}},
          {{name:'月租收益率（%）',type:'bar',data:pYield,xAxisIndex:0,label:{{show:true,position:'top',color:muted,fontSize:9}},itemStyle:{{borderRadius:[4,4,0,0],opacity:0.6}}}}
        ]
      }});
    }}
  }})();
}})();"""
    (OUT / "assets" / "charts.js").write_text(js, encoding="utf-8")


def write_index():
    reports = sorted(
        [p for p in (OUT / "reports").glob("*.html") if len(p.stem) == 10 and p.stem[:4].isdigit()],
        reverse=True,
    )
    items = "\n".join(f'<li><a href="reports/{p.name}">{p.stem}</a></li>' for p in reports[:30])
    html = f"""<!-- Generated by Trae Work -->
<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"><title>CMIS Daily</title><style>body{{font-family:system-ui;background:#07111f;color:#ecf4ff;line-height:1.7;margin:0}}main{{width:min(960px,92vw);margin:0 auto;padding:56px 0}}a{{color:#68e1fd}}.card{{border:1px solid #23344f;border-radius:18px;padding:20px;background:#101b2d;margin:18px 0}}</style></head><body><main><h1>全球算力市场情报门户</h1><div class="card"><p>最新报告：<a href="latest.html">电脑版</a>｜<a href="latest-mobile.html">手机版</a></p><p>Data Freeze：{FREEZE_LABEL}｜Report Version：{REPORT_VERSION}｜Prompt Version：{PROMPT_VERSION}</p></div><h2>历史归档</h2><ul>{items}</ul></main></body></html>"""
    (OUT / "index.html").write_text(html, encoding="utf-8")


def main():
    for d in ["reports", "data", "assets", "_shared/js", "_shared/fonts"]:
        (OUT / d).mkdir(parents=True, exist_ok=True)
    # 2026-11-30 修复：snapshot 写盘前补齐汇率字段。
    # 原先 fx 赋值发生在 render_html()（写盘之后），导致 snapshot 的 fx_rate/fx_rate_source 恒为 None。
    _fx, _fx_src, _fx_at = _load_fx_rate()
    SNAPSHOT["fx_rate"] = round(_fx, 4)
    SNAPSHOT["fx_rate_source"] = _fx_src
    SNAPSHOT["fx_rate_fetched_at"] = _fx_at
    (OUT / "data" / f"cmis_snapshot_{DATE}.json").write_text(json.dumps(SNAPSHOT, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "data" / f"audit_{DATE}.json").write_text(json.dumps(AUDIT, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "data" / f"rejected_{DATE}.json").write_text(json.dumps(REJECTED, ensure_ascii=False, indent=2), encoding="utf-8")
    history_path = OUT / "data" / "history.jsonl"
    rows = []
    if history_path.exists():
        for line in history_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("date") != DATE:
                rows.append(row)
    rows.append(SNAPSHOT)
    history_path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n", encoding="utf-8")
    write_charts()
    (OUT / "latest.html").write_text(render_html("./"), encoding="utf-8")
    (OUT / "latest-mobile.html").write_text(render_mobile_html("./", "latest.html"), encoding="utf-8")
    (OUT / "reports" / f"{DATE}.html").write_text(render_html("../"), encoding="utf-8")
    (OUT / "reports" / f"{DATE}-mobile.html").write_text(render_mobile_html("../", f"{DATE}.html"), encoding="utf-8")
    write_index()


if __name__ == "__main__":
    main()
