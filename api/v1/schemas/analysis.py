# -*- coding: utf-8 -*-
"""
===================================
分析相关模型
===================================

职责：
1. 定义分析请求和响应模型
2. 定义任务状态模型
3. 定义异步任务队列相关模型
"""

from typing import Optional, List, Any, Dict
from enum import Enum

from pydantic import AliasChoices, BaseModel, Field
from src.utils.analysis_metadata import SELECTION_SOURCE_PATTERN


class TaskStatusEnum(str, Enum):
    """任务状态枚举"""
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class AnalyzeRequest(BaseModel):
    """Analysis request parameters"""
    
    stock_code: Optional[str] = Field(
        None, 
        description="单只股票代码", 
        example="600519"
    )
    stock_codes: Optional[List[str]] = Field(
        None, 
        description="多只股票代码（与 stock_code 二选一）",
        example=["600519", "000858"]
    )
    report_type: str = Field(
        "detailed",
        description="报告类型：simple(精简) / detailed(完整) / full(完整) / brief(简洁)",
        pattern="^(simple|detailed|full|brief)$",
    )
    force_refresh: bool = Field(
        False,
        description="是否强制刷新（忽略缓存）"
    )
    async_mode: bool = Field(
        False,
        description="是否使用异步模式"
    )
    stock_name: Optional[str] = Field(
        None,
        description="用户选中的股票名称（自动补全时提供）",
        example="贵州茅台"
    )
    original_query: Optional[str] = Field(
        None,
        description="用户原始输入（如茅台、gzmt、600519）",
        example="茅台"
    )
    selection_source: Optional[str] = Field(
        None,
        description="股票选择来源：manual(手动输入) | autocomplete(自动补全) | import(导入) | image(图片识别)",
        pattern=SELECTION_SOURCE_PATTERN,
        example="autocomplete"
    )
    notify: bool = Field(
        True,
        description="是否发送推送通知（Telegram/企业微信等）"
    )
    skills: Optional[List[str]] = Field(
        None,
        validation_alias=AliasChoices("skills", "strategies"),
        description="本次分析使用的策略 skill ID 列表；兼容 legacy strategies 字段",
        example=["bull_trend", "growth_quality"]
    )

    class Config:
        json_schema_extra = {
            "example": {
                "stock_code": "600519",
                "report_type": "detailed",
                "force_refresh": False,
                "async_mode": False,
                "stock_name": "贵州茅台",
                "original_query": "茅台",
                "selection_source": "autocomplete",
                "notify": True,
                "skills": ["bull_trend"]
            }
        }


class MarketReviewRequest(BaseModel):
    """Market review trigger parameters."""

    send_notification: bool = Field(
        True,
        description="是否在大盘复盘完成后发送推送通知",
    )


class MarketReviewAccepted(BaseModel):
    """Market review background task accepted response."""

    status: str = Field("accepted", description="提交状态")
    message: str = Field(..., description="提示信息")
    send_notification: bool = Field(..., description="是否发送通知")
    task_id: Optional[str] = Field(
        None,
        description="任务 ID（仅当任务实际提交时返回）",
    )


class DailyPicksAccepted(BaseModel):
    """Daily stock picks background task accepted response."""

    status: str = Field("accepted", description="提交状态")
    message: str = Field(..., description="提示信息")
    task_id: Optional[str] = Field(
        None,
        description="任务 ID（仅当任务实际提交时返回）",
    )


class DailyPicksLatestResponse(BaseModel):
    """Latest persisted daily picks report."""

    content: Optional[str] = Field(None, description="Markdown 报告正文")
    date: Optional[str] = Field(None, description="报告日期 YYYY-MM-DD")
    filename: Optional[str] = Field(None, description="文件名")


class StockMemoryAccepted(BaseModel):
    """Stock memory (track pool) background task accepted response."""

    status: str = Field("accepted", description="提交状态")
    message: str = Field(..., description="提示信息")
    task_id: Optional[str] = Field(
        None,
        description="任务 ID（仅当任务实际提交时返回）",
    )


class StockMemoryLatestResponse(BaseModel):
    """Latest persisted stock memory daily report."""

    content: Optional[str] = Field(None, description="Markdown 报告正文")
    date: Optional[str] = Field(None, description="报告日期 YYYY-MM-DD")
    filename: Optional[str] = Field(None, description="文件名")


class StockMemoryMissingDataItem(BaseModel):
    """单条缺失数据说明（复盘可视化）。"""

    key: str = Field(..., description="缺失项键")
    label: str = Field(..., description="展示标签")
    detail: str = Field(..., description="说明")


class StockMemoryPoolSnapshot(BaseModel):
    """跟踪池条目在复盘卡片中的摘要。"""

    status: Optional[str] = Field(None, description="watch | holding | closed")
    source: Optional[str] = Field(None, description="入池来源")
    entry_reason: Optional[str] = Field(None, description="入池理由")
    last_review_date: Optional[str] = Field(None, description="最近复盘日期")


class StockMemoryDashboardItem(BaseModel):
    """单只股票的复盘可视化卡片。"""

    code: str = Field(..., description="股票代码")
    name: Optional[str] = Field(None, description="股票名称")
    pool: StockMemoryPoolSnapshot = Field(
        default_factory=StockMemoryPoolSnapshot,
        description="跟踪池摘要",
    )
    facts: Dict[str, Any] = Field(
        default_factory=dict,
        description="机器事实（含 judgment_basis、missing_data、evaluation）",
    )
    report_excerpt: Optional[str] = Field(None, description="报告摘要片段")
    review_status: str = Field(
        "not_reviewed",
        description="from_log | live | not_reviewed | error",
    )


class StockMemoryDashboardResponse(BaseModel):
    """跟踪复盘可视化面板数据。"""

    review_date: Optional[str] = Field(None, description="review_log 日期")
    target_trade_date: Optional[str] = Field(None, description="面向的下一交易日")
    band_pct: float = Field(1.5, description="中性波动带（%）")
    judgment_rules: List[str] = Field(
        default_factory=list,
        description="全局判定规则说明",
    )
    summary: Dict[str, int] = Field(
        default_factory=dict,
        description="verdict 汇总计数",
    )
    pool_count: int = Field(0, description="活跃跟踪池数量")
    items: List[StockMemoryDashboardItem] = Field(
        default_factory=list,
        description="逐股卡片",
    )
    has_review_log: bool = Field(False, description="是否存在 review_log")
    live: bool = Field(False, description="是否实时拉取")


class TrackPoolItem(BaseModel):
    """Single entry in data/track_pool.json."""

    code: str = Field(..., description="股票代码")
    name: Optional[str] = Field(None, description="股票名称")
    status: Optional[str] = Field(None, description="watch | holding | closed")
    source: Optional[str] = Field(None, description="入池来源")
    entered_date: Optional[str] = Field(None, description="入池日期")
    cost_price: Optional[float] = Field(None, description="成本价")
    target_price: Optional[float] = Field(None, description="目标价")
    stop_loss_price: Optional[float] = Field(None, description="止损价")
    entry_reason: Optional[str] = Field(None, description="入池理由（CRM 核心字段）")
    expected_period: Optional[str] = Field(None, description="预期持有周期")
    notes: Optional[str] = Field(None, description="备注")
    last_review_date: Optional[str] = Field(None, description="最近复盘日期")


class TrackPoolResponse(BaseModel):
    """Track pool list for Web UI."""

    items: List[TrackPoolItem] = Field(default_factory=list, description="跟踪池条目")
    count: int = Field(0, description="条目数量")


class TrackPoolAddRequest(BaseModel):
    """手动或从选股加入跟踪池。"""

    code: str = Field(..., description="股票代码")
    name: str = Field("", description="股票名称")
    entry_reason: str = Field(..., min_length=15, max_length=60, description="入池理由")
    source: str = Field("daily_picks_manual", description="来源标识")
    target_price: Optional[float] = Field(None, description="目标价")
    stop_loss_price: Optional[float] = Field(None, description="止损价")
    expected_period: Optional[str] = Field("短线3-8天", description="预期周期")


class TrackPoolPatchRequest(BaseModel):
    """更新跟踪池条目。"""

    status: Optional[str] = Field(None, description="watch | holding | closed")
    entry_reason: Optional[str] = Field(None, min_length=15, max_length=60)
    target_price: Optional[float] = None
    stop_loss_price: Optional[float] = None
    expected_period: Optional[str] = None
    notes: Optional[str] = None
    cost_price: Optional[float] = None


class TrackPoolAddResponse(BaseModel):
    added: bool = Field(..., description="是否新增（已存在则为 false）")
    message: str = Field(..., description="提示")


class TrackPoolAnalysisGapItem(BaseModel):
    """跟踪池内尚未有首页全量分析的标的。"""

    code: str = Field(..., description="股票代码")
    name: Optional[str] = Field(None, description="名称")
    status: Optional[str] = Field(None, description="watch | holding")
    source: Optional[str] = Field(None, description="入池来源")
    reason: str = Field("no_home_analysis", description="缺口原因")
    detail: str = Field("", description="说明")


class TrackPoolAnalysisGapsResponse(BaseModel):
    """跟踪池 vs analysis_history 缺口。"""

    stale_days: int = Field(30, description="判定窗口（天）")
    checked_at: Optional[str] = Field(None, description="检查时间")
    pool_count: int = Field(0, description="活跃跟踪池数量")
    covered_count: int = Field(0, description="窗口内已有分析记录")
    missing_count: int = Field(0, description="缺分析记录数量")
    missing: List[TrackPoolAnalysisGapItem] = Field(default_factory=list)
    missing_codes: List[str] = Field(default_factory=list)


class TrackPoolAnalyzeGapsRequest(BaseModel):
    """一键分析跟踪池标的。"""

    scope: str = Field(
        "missing",
        description="missing=仅未覆盖；all=跟踪池全部活跃标的",
        pattern="^(missing|all)$",
    )
    stale_days: int = Field(30, ge=1, le=365, description="scope=missing 时的判定窗口（天）")
    report_type: str = Field("detailed", description="报告类型")
    notify: bool = Field(False, description="是否推送通知")
    force_refresh: bool = Field(True, description="是否强制刷新")


class TrackPoolAnalyzePoolRequest(BaseModel):
    """一键分析跟踪池（首页全量报告）。"""

    report_type: str = Field("detailed", description="报告类型")
    notify: bool = Field(False, description="是否推送通知")
    force_refresh: bool = Field(True, description="是否强制刷新")
    only_missing: bool = Field(
        True,
        description="true=仅缺口标的；false=池内全部 watch/holding",
    )
    stale_days: int = Field(30, ge=1, le=365, description="only_missing 时判定窗口")


class DailyPicksPickItem(BaseModel):
    code: str
    name: Optional[str] = None
    signal_score: Optional[float] = None
    composite_score: Optional[float] = None
    inflow_5d: Optional[float] = None
    track: Optional[str] = None


class DailyPicksPicksResponse(BaseModel):
    date: Optional[str] = None
    winrate: List[DailyPicksPickItem] = Field(default_factory=list)
    momentum: List[DailyPicksPickItem] = Field(default_factory=list)


class AnalysisResultResponse(BaseModel):
    """分析结果响应模型"""
    
    query_id: str = Field(..., description="分析记录唯一标识")
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    report: Optional[Any] = Field(None, description="分析报告")
    created_at: str = Field(..., description="创建时间")
    
    class Config:
        json_schema_extra = {
            "example": {
                "query_id": "abc123def456",
                "stock_code": "600519",
                "stock_name": "贵州茅台",
                "report": {
                    "summary": {
                        "sentiment_score": 75,
                        "operation_advice": "持有"
                    }
                },
                "created_at": "2024-01-01T12:00:00"
            }
        }


class TaskAccepted(BaseModel):
    """异步任务接受响应"""
    
    task_id: str = Field(..., description="任务 ID，用于查询状态")
    status: str = Field(
        ..., 
        description="任务状态",
        pattern="^(pending|processing)$"
    )
    message: Optional[str] = Field(None, description="提示信息")
    
    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "task_abc123",
                "status": "pending",
                "message": "Analysis task accepted"
            }
        }


class BatchTaskAcceptedItem(BaseModel):
    """批量异步任务中的单个成功提交项。"""

    task_id: str = Field(..., description="任务 ID，用于查询状态")
    stock_code: str = Field(..., description="股票代码")
    status: str = Field(
        ...,
        description="任务状态",
        pattern="^(pending|processing)$"
    )
    message: Optional[str] = Field(None, description="提示信息")

    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "task_abc123",
                "stock_code": "600519",
                "status": "pending",
                "message": "分析任务已加入队列: 600519"
            }
        }


class BatchDuplicateTaskItem(BaseModel):
    """批量异步任务中的重复提交项。"""

    stock_code: str = Field(..., description="股票代码")
    existing_task_id: str = Field(..., description="已存在的任务 ID")
    message: str = Field(..., description="错误信息")

    class Config:
        json_schema_extra = {
            "example": {
                "stock_code": "600519",
                "existing_task_id": "task_existing_123",
                "message": "股票 600519 正在分析中 (task_id: task_existing_123)"
            }
        }


class BatchTaskAcceptedResponse(BaseModel):
    """批量异步任务接受响应。"""

    accepted: List[BatchTaskAcceptedItem] = Field(default_factory=list, description="成功提交的任务列表")
    duplicates: List[BatchDuplicateTaskItem] = Field(default_factory=list, description="重复而跳过的任务列表")
    message: str = Field(..., description="汇总信息")

    class Config:
        json_schema_extra = {
            "example": {
                "accepted": [
                    {
                        "task_id": "task_abc123",
                        "stock_code": "600519",
                        "status": "pending",
                        "message": "分析任务已加入队列: 600519"
                    }
                ],
                "duplicates": [
                    {
                        "stock_code": "000858",
                        "existing_task_id": "task_existing_456",
                        "message": "股票 000858 正在分析中 (task_id: task_existing_456)"
                    }
                ],
                "message": "已提交 1 个任务，1 个重复跳过"
            }
        }


class TaskStatus(BaseModel):
    """Task status model"""
    
    task_id: str = Field(..., description="任务 ID")
    status: str = Field(
        ..., 
        description="任务状态",
        pattern="^(pending|processing|completed|failed)$"
    )
    progress: Optional[int] = Field(
        None, 
        description="进度百分比 (0-100)",
        ge=0,
        le=100
    )
    result: Optional[AnalysisResultResponse] = Field(
        None, 
        description="分析结果（仅在 completed 时存在）"
    )
    market_review_report: Optional[str] = Field(
        None,
        description="大盘复盘任务返回的报告文本（仅大盘复盘任务）",
    )
    daily_picks_report: Optional[str] = Field(
        None,
        description="每日选股任务返回的报告文本（仅每日选股任务）",
    )
    stock_memory_report: Optional[str] = Field(
        None,
        description="跟踪池日复盘任务返回的报告文本（仅 stock_memory 任务）",
    )
    error: Optional[str] = Field(
        None, 
        description="错误信息（仅在 failed 时存在）"
    )
    stock_name: Optional[str] = Field(None, description="股票名称")
    original_query: Optional[str] = Field(None, description="用户原始输入")
    selection_source: Optional[str] = Field(
        None,
        description="选择来源",
        pattern=SELECTION_SOURCE_PATTERN,
    )
    skills: Optional[List[str]] = Field(None, description="本次任务使用的策略 skill ID 列表")
    
    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "task_abc123",
                "status": "completed",
                "progress": 100,
                "result": None,
                "market_review_report": None,
                "error": None,
                "stock_name": "贵州茅台",
                "original_query": "茅台",
                "selection_source": "autocomplete",
                "skills": ["bull_trend"]
            }
        }


class TaskInfo(BaseModel):
    """
    Task details model

    Used for task list and SSE event delivery
    """
    
    task_id: str = Field(..., description="任务 ID")
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    status: TaskStatusEnum = Field(..., description="任务状态")
    progress: int = Field(0, description="进度百分比 (0-100)", ge=0, le=100)
    message: Optional[str] = Field(None, description="状态消息")
    report_type: str = Field("detailed", description="报告类型")
    created_at: str = Field(..., description="创建时间")
    started_at: Optional[str] = Field(None, description="开始执行时间")
    completed_at: Optional[str] = Field(None, description="完成时间")
    error: Optional[str] = Field(None, description="错误信息（仅在 failed 时存在）")
    original_query: Optional[str] = Field(None, description="用户原始输入")
    selection_source: Optional[str] = Field(
        None,
        description="选择来源",
        pattern=SELECTION_SOURCE_PATTERN,
    )
    skills: Optional[List[str]] = Field(None, description="本次任务使用的策略 skill ID 列表")
    
    class Config:
        json_schema_extra = {
            "example": {
                "task_id": "abc123def456",
                "stock_code": "600519",
                "stock_name": "贵州茅台",
                "status": "processing",
                "progress": 50,
                "message": "正在分析中...",
                "report_type": "detailed",
                "created_at": "2026-02-05T10:30:00",
                "started_at": "2026-02-05T10:30:01",
                "completed_at": None,
                "error": None,
                "original_query": "茅台",
                "selection_source": "autocomplete",
                "skills": ["bull_trend"]
            }
        }


class TaskListResponse(BaseModel):
    """任务列表响应模型"""
    
    total: int = Field(..., description="任务总数")
    pending: int = Field(..., description="等待中的任务数")
    processing: int = Field(..., description="处理中的任务数")
    tasks: List[TaskInfo] = Field(..., description="任务列表")
    
    class Config:
        json_schema_extra = {
            "example": {
                "total": 3,
                "pending": 1,
                "processing": 2,
                "tasks": []
            }
        }


class DuplicateTaskErrorResponse(BaseModel):
    """重复任务错误响应模型"""
    
    error: str = Field("duplicate_task", description="错误类型")
    message: str = Field(..., description="错误信息")
    stock_code: str = Field(..., description="股票代码")
    existing_task_id: str = Field(..., description="已存在的任务 ID")
    
    class Config:
        json_schema_extra = {
            "example": {
                "error": "duplicate_task",
                "message": "股票 600519 正在分析中",
                "stock_code": "600519",
                "existing_task_id": "abc123def456"
            }
        }
