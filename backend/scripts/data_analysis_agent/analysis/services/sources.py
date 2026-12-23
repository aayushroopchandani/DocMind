from __future__ import annotations

from ..models import AnalysisRequirements, DatasetProfiles, EvidencePackage


def open_sheet_is_the_source(
    requirements: AnalysisRequirements,
    evidence: EvidencePackage,
    profiles: DatasetProfiles,
) -> bool:
    """Tell whether the question is only about the spreadsheet that is open.

    Nothing has to be searched for then. The planner gets the question and the
    sheet's real columns, so it can tell what "total sales" means. The word rules
    behind the requirements can't: they looked for a "total sales" column and
    stopped the question.
    """

    if any(item.source_type != "spreadsheet_range" for item in evidence.datasets):
        return False
    profiled_ids = {profile.dataset_id for profile in profiles.profiles}
    sheet_ids = {
        dataset.document_id
        for dataset in evidence.datasets
        if dataset.dataset_id in profiled_ids
    }
    return bool(sheet_ids) and sheet_ids.issuperset(
        requirements.selected_document_ids
    )


__all__ = ["open_sheet_is_the_source"]
