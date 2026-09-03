"""分配分析留痕（委托 session_storage）。"""

from __future__ import annotations

from typing import Any

import pandas as pd

from .session_storage import save_assignment_session


def save_assignment_run(
    result: dict[str, Any],
    *,
    bi_df: pd.DataFrame | None = None,
    feishu_df: pd.DataFrame | None = None,
    bi_period: dict[str, str] | None = None,
    assignment_cfg: dict[str, Any] | None = None,
    assignment_date: str | None = None,
    config_path: str = "config.yaml",
) -> dict[str, str]:
    return save_assignment_session(
        bi_df if bi_df is not None else pd.DataFrame(),
        feishu_df if feishu_df is not None else pd.DataFrame(),
        result,
        bi_period=bi_period,
        assignment_cfg=assignment_cfg,
        assignment_date=assignment_date,
        config_path=config_path,
    )
