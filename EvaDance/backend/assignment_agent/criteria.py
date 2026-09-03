"""分配评估准则定义。"""

from __future__ import annotations

from typing import Any


def get_assignment_criteria() -> dict[str, Any]:
    """返回优化师与剧目的评估准则，供前端展示与分配逻辑引用。"""
    return {
        "title": "TTminis 剧目分配规则",
        "version": "2.0",
        "core_rule": "0824周规则：按上一周期各组「消耗×ROAS」计算收入，以收入占全平台总收入的比例确定本周期各组剧目配额；组内按优化师负载确定具体负责人。",
        "sections": [
            {
                "id": "group_quota",
                "title": "组级配额准则（0824规则）",
                "description": "与飞书文档「TTminis剧目分配规则」一致。",
                "rules": [
                    {
                        "name": "收入计算",
                        "weight": "100%",
                        "source": "Satori BI · 消耗 + ROI0",
                        "detail": "每位优化师收入 = 消耗 × ROAS（ROI0）；组收入 = 组内优化师收入之和。",
                    },
                    {
                        "name": "收入占比",
                        "weight": "100%",
                        "source": "组收入汇总",
                        "detail": "各组收入 ÷ 全平台总收入 = 本周期剧目分配比例（如一组69%、二组19%、三组12%）。",
                    },
                    {
                        "name": "配额折算",
                        "weight": "—",
                        "source": "飞书待分配剧目数",
                        "detail": "待分配剧目总数 × 各组收入占比，采用最大余数法取整。",
                    },
                    {
                        "name": "排除规则",
                        "weight": "—",
                        "source": "配置 excluded_optimizers",
                        "detail": "不参与分组的优化师（如 DA1181、ZJ）不计入各组消耗与收入。",
                    },
                ],
            },
            {
                "id": "optimizer",
                "title": "优化师评估准则",
                "description": "在组内确定具体负责的优化师。",
                "rules": [
                    {
                        "name": "当前负载",
                        "weight": "优先",
                        "source": "飞书分配表",
                        "detail": "优先分配给本组内当前已承接剧目最少的优化师。",
                    },
                    {
                        "name": "组内成员",
                        "weight": "必须",
                        "source": "assignment.groups 配置",
                        "detail": "仅在配置的分组内分配，不会跨组指派。",
                    },
                ],
            },
            {
                "id": "drama",
                "title": "剧目评估准则",
                "description": "判断哪些剧目进入本周期分配池。",
                "rules": [
                    {
                        "name": "待分配状态",
                        "weight": "必须",
                        "source": "飞书优化师字段",
                        "detail": "仅优化师栏为空的记录进入分配；已填写视为已锁定。",
                    },
                ],
            },
            {
                "id": "audit",
                "title": "留痕要求",
                "description": "每次分析自动保存计算过程，便于审计追溯。",
                "rules": [
                    {
                        "name": "分析留痕",
                        "weight": "必须",
                        "source": "data/{日期}_第N次分配/",
                        "detail": "每次分配一个文件夹，内含 分配规则.csv、记录信息.csv、bi数据.csv、feishu数据.csv。",
                    },
                    {
                        "name": "写入留痕",
                        "weight": "必须",
                        "source": "data/{日期}_第N次分配/记录信息.csv",
                        "detail": "确认写入飞书后，系统将本次填写的字段与结果写入 记录信息.csv。",
                    },
                ],
            },
        ],
    }
