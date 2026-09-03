"""分配规则留痕（兼容旧 import，实现已迁至 session_storage）。"""

from __future__ import annotations

from .session_storage import (
    compute_assignment_fingerprint,
    create_session_dir,
    get_data_root,
    list_assignment_sessions,
)

# 兼容旧代码
list_assignment_rule_runs = list_assignment_sessions
get_rules_root = get_data_root
get_rules_run_dir = create_session_dir
