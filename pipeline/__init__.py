"""The CSV import processing pipeline.

    Acquire -> Validate -> Clean -> Process -> Store -> Report   (then: REST API + charts)

Each stage is its own class in its own module and overrides ``run()``.
``Pipeline`` runs them in order and logs records in/out, errors and time per
stage to the ``pipeline_stage_logs`` table and ``logs/pipeline.log``.
Run it from the command line with ``python -m pipeline.run``.
"""
from pipeline.base import PipelineContext, PipelineStage, StageResult
from pipeline.runner import Pipeline, default_stages, run_import

__all__ = ["Pipeline", "PipelineContext", "PipelineStage", "StageResult", "default_stages", "run_import"]
