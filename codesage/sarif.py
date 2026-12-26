"""
SARIF 2.1.0 exporter for CodeSage audit findings (compatible with GitHub Code Scanning & VS Code).
"""
from typing import Any, Dict, List

_SEVERITY_TO_SARIF_LEVEL = {
    "critical": "error",
    "high": "error",
    "medium": "warning",
    "low": "note",
    "info": "note",
}


def issues_to_sarif(
    issues: List[Dict[str, Any]], tool_version: str = "0.2.0"
) -> Dict[str, Any]:
    """Convert CodeSage audit issues into a valid SARIF v2.1.0 report."""
    rules: Dict[str, Dict[str, Any]] = {}
    results: List[Dict[str, Any]] = []

    for idx, issue in enumerate(issues, start=1):
        category = str(issue.get("category") or "misc").lower()
        title = str(issue.get("title") or "CodeSage Finding")
        severity = str(issue.get("severity") or "medium").lower()
        level = _SEVERITY_TO_SARIF_LEVEL.get(severity, "warning")
        rule_id = f"CODESAGE-{category.upper()}-{idx:03d}"

        if rule_id not in rules:
            rules[rule_id] = {
                "id": rule_id,
                "name": title,
                "shortDescription": {"text": title},
                "fullDescription": {
                    "text": str(issue.get("description") or title)
                },
                "properties": {"category": category, "severity": severity},
            }

        desc = str(issue.get("description") or title)
        rec = str(issue.get("recommendation") or "")
        message = f"{desc} Recommendation: {rec}".strip() if rec else desc
        file_uri = str(issue.get("file") or "unknown").replace("\\", "/")
        start_line = max(1, int(issue.get("line") or 1))

        results.append(
            {
                "ruleId": rule_id,
                "level": level,
                "message": {"text": message},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": file_uri},
                            "region": {"startLine": start_line},
                        }
                    }
                ],
                "properties": {
                    "confidence": float(issue.get("confidence", 0.5)),
                    "severity": severity,
                },
            }
        )

    return {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "CodeSage",
                        "version": tool_version,
                        "informationUri": "https://github.com/aakifsaf/codesage",
                        "rules": list(rules.values()),
                    }
                },
                "results": results,
            }
        ],
    }
