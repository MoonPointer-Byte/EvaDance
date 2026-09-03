"""兼容层：优化师逻辑已迁至 EvaDance.backend.assignment_agent。"""

from EvaDance.backend.assignment_agent import (  # noqa: F401
    analyze_bi_data,
    analyze_feishu_assignments,
    apply_optimizer_assignments,
    propose_assignments,
)

__all__ = [
    "analyze_bi_data",
    "analyze_feishu_assignments",
    "propose_assignments",
    "apply_optimizer_assignments",
]
