"""Admin API of the tool security reviews and tool patches of the loaded tools.

Admins only: outstanding findings and advisories tell an attacker which tools of a server are open. Tools are
named by query parameters, as their ids can be Tool Shed guids with slashes.
"""

from fastapi import Query

from galaxy.tool_util.security.assessment import (
    Disposition,
    FindingKind,
    ReviewStatus,
    ToolAssessment,
)
from galaxy.webapps.galaxy.services.tool_security import (
    PatchedFilter,
    Severity,
    ToolPatchFileView,
    ToolSecurityListQuery,
    ToolSecurityOverview,
    ToolSecurityService,
)
from . import (
    depends,
    Router,
)

router = Router(tags=["tool_security"])


@router.cbv
class FastAPIToolSecurity:
    service: ToolSecurityService = depends(ToolSecurityService)

    @router.get(
        "/api/admin/tool_security",
        summary="The tool security review mode, tool patch collections and counts over the loaded tools",
        require_admin=True,
    )
    def overview(
        self,
        summary: bool = Query(True, description="Count the loaded tools by status and disposition (a pass over all)."),
    ) -> ToolSecurityOverview:
        """Whether tools are reviewed at load and their jobs refused, the configured tool patch collections, counts
        of the loaded tools by review status and disposition, and the descriptions of every rule and uncheckable
        code."""
        return self.service.overview(summary)

    @router.get(
        "/api/admin/tool_security/tools",
        summary="The tool security assessment of every loaded tool version",
        require_admin=True,
    )
    def tools(
        self,
        status: ReviewStatus | None = Query(None, description="Only tools with this review status."),
        disposition: Disposition | None = Query(None, description="Only tools with a rule of this disposition."),
        kind: FindingKind | None = Query(None, description="Only tools with a finding of this kind."),
        min_severity: Severity | None = Query(None, description="Only tools with a finding of this severity or worse."),
        patched: PatchedFilter | None = Query(
            None, description="any: a patch file matched; applied, mismatch: a unit in that state; none: unmatched."
        ),
        has_codes: bool | None = Query(None, description="Only tools with (or without) uncheckable codes."),
        advisories: bool | None = Query(None, description="Only tools with (or without) outstanding advisories."),
        q: str | None = Query(None, description="A substring of the tool's id or name."),
    ) -> list[ToolAssessment]:
        """What each loaded tool holds: its patch states and the review stored when it loaded. No review runs."""
        query = ToolSecurityListQuery(
            status=status,
            disposition=disposition,
            kind=kind,
            min_severity=min_severity,
            patched=patched,
            has_codes=has_codes,
            advisories=advisories,
            q=q,
        )
        assessments: list[ToolAssessment] = self.service.tools(query)
        return assessments

    @router.get(
        "/api/admin/tool_security/tool",
        summary="The tool security assessment of one tool, with a review run now",
        require_admin=True,
    )
    def tool(
        self,
        tool_id: str = Query(..., description="The tool's id or guid."),
        tool_version: str | None = Query(None, description="The tool's version; its default version when unset."),
    ) -> ToolAssessment:
        """Reviews the source the tool runs and, when a tool patch applied, the tool file before its patches."""
        return self.service.tool(tool_id, tool_version)

    @router.get(
        "/api/admin/tool_patches/file",
        summary="One tool patch file that a loaded tool matched",
        require_admin=True,
    )
    def patch_file(
        self,
        collection: str = Query(..., description="The collection's name."),
        path: str = Query(..., description="The file's path in the collection, as a patch state names it."),
    ) -> ToolPatchFileView:
        """The parsed file and its text. Only files whose path a loaded tool's patch state names are served."""
        return self.service.patch_file(collection, path)
