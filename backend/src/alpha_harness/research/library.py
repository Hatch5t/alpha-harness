"""Import declarative AIAC material and verify it against the caller-supplied source bytes."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from ..db.models import Template
from ..db.sqlite import Database, snapshot
from ..engine.lifecycle import configuration_key
from ..labs.fastexpr import data_fields, parse, walk
from ..labs.notebook_import import preview_notebook


async def import_library(
    db: Database, notebook: bytes, manifest: dict[str, Any], source: bytes
) -> dict[str, int]:
    preview = preview_notebook(notebook)
    digest = hashlib.sha256(source).hexdigest()
    if digest != manifest["sourceSha256"]:
        raise ValueError("Original source hash mismatch.")
    records = json.loads(source)
    docs = {doc.text: doc for doc in preview.templates}
    candidates = manifest["candidates"]
    if len(docs) != len(candidates) or set(docs) != {item["expression"] for item in candidates}:
        raise ValueError("Notebook declarations and manifest expressions disagree.")
    indices = [i for item in candidates for i in item["sourceRecordIndices"]]
    if sorted(indices) != list(range(len(records))):
        raise ValueError("Source record references are missing or repeated.")
    total = created = 0
    async with db.session() as session:
        for item in candidates:
            expression = item["expression"]
            doc = docs[expression]
            original = [records[i] for i in item["sourceRecordIndices"]]
            configs = item["originalConfigurations"]
            if [row["alpha_settings"] for row in original] != configs or any(
                row["alpha_expression"] != expression
                or row["alpha_settings"]["regular"] != expression
                for row in original
            ):
                raise ValueError("Historical configurations disagree with original records.")
            for field, declared in [
                ("economic_rationale", "originalRationaleUnverified"),
                ("operators_used", "declaredOperatorsUnverified"),
                ("data_fields_used", "declaredFieldsUnverified"),
            ]:
                if original[0][field] != item[declared]:
                    raise ValueError("Historical declarations disagree with original records.")
            tree = parse(expression)
            fields = set(data_fields(tree, grouping=True))
            operators = {n.value for _, n in walk(tree) if n.kind == "call"}
            key = hashlib.sha256((digest + "\n" + expression).encode()).hexdigest()
            history = item | {
                "source": manifest["source"],
                "sourceSha256": digest,
                "notebookSha256": preview.source_sha256,
                "sourceRecords": original,
                "status": "IMPORTED_UNVALIDATED",
                "parsedFields": sorted(fields),
                "parsedOperators": sorted(operators),
                "fieldDeclarationDifferences": sorted(
                    fields ^ set(item["declaredFieldsUnverified"])
                ),
                "operatorDeclarationDifferences": sorted(
                    operators ^ set(item["declaredOperatorsUnverified"])
                ),
                "family": "Reported ownership and holder portfolios",
                "parentCandidateId": None,
                "publicationTiming": "unknown",
                "validationExposure": "unknown",
                "configurationKeys": [configuration_key(c) for c in configs],
            }
            inserted = await session.scalar(
                insert(Template)
                .values(
                    library_key=key,
                    name=doc.name,
                    source=expression,
                    description=doc.description,
                    parsed={"version": 2, "text": expression, "variables": {}},
                    origin="template-lab",
                    historical_source=history,
                    tags=[],
                )
                .on_conflict_do_nothing(index_elements=["library_key"])
                .returning(Template.id)
            )
            if inserted is None:
                existing = await session.scalar(
                    select(Template.historical_source).where(Template.library_key == key)
                )
                if existing != history:
                    raise ValueError(
                        "Existing library provenance differs. Review the import as a revision."
                    )
            total += len(configs)
            created += int(inserted is not None)
    return {"expressions": len(docs), "configurations": total, "inserted": created}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("database", "notebook", "manifest", "source"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    snapshot(args.database, "assistant-library-v1")
    db = Database(args.database)
    try:
        await db.create_all()
        result = await import_library(
            db,
            args.notebook.read_bytes(),
            json.loads(args.manifest.read_bytes()),
            args.source.read_bytes(),
        )
        print(json.dumps(result))  # noqa: T201
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
