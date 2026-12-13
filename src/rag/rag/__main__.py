"""Command line for the RAG component.

  python -m rag index [--input data/docs.jsonl] [--latest-releases N]   chunk + embed the corpus into Chroma
  python -m rag query "<question>" [--top-k N] [--doc-type T] [--repo OWNER/NAME]
  python -m rag serve [--host 0.0.0.0] [--port 8001]            HTTP retrieval service (see api.py)
  python -m rag publish-index --corpus URI --dest gs://...      build + upload the index (publish_index.py)
  python -m rag audit [--archive FILE|gs://...] [--out report.json]   check every indexed chunk against the
                                                                content rules; no query, no model (audit.py)

`serve` also reads FOMO_RAG_INDEX_URI (download the vector store first, rag/fetch_index.py),
FOMO_LOG_FORMAT (json | text, rag/logs.py) and PORT (Cloud Run).
"""
from __future__ import annotations

import argparse
import os

from rag.index import build_index
from rag.retrieve import format_context, retrieve


def main():
    parser = argparse.ArgumentParser(
        description="FOMOsavior RAG"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    # -------------------------
    # Index command
    # -------------------------
    index_parser = subparsers.add_parser(
        "index",
        help="Chunk and index corpus documents",
    )

    index_parser.add_argument(
        "--input",
        default="../../data/docs.jsonl",
        help="Path to the corpus docs.jsonl",
    )

    index_parser.add_argument(
        "--latest-releases",
        type=int,
        default=None,
        metavar="N",
        help="Index only each repository's N most recent release notes (default: all); READMEs and HN stories are always indexed",
    )

    # -------------------------
    # Publish-index command
    # -------------------------
    publish_parser = subparsers.add_parser(
        "publish-index",
        help="Build the index from the published corpus and upload it (the Cloud Run job, see publish_index.py)",
    )
    publish_parser.add_argument("--corpus", required=True, help="docs.jsonl(.gz): a gs:// URI or a local path")
    publish_parser.add_argument("--dest", required=True, help="gs:// folder for the archive and its manifest")
    publish_parser.add_argument("--latest-releases", type=int, default=None, metavar="N")
    publish_parser.add_argument("--work", default="/tmp/rag-index", help="Scratch folder (emptied first)")

    # -------------------------
    # Query command
    # -------------------------
    query_parser = subparsers.add_parser(
        "query",
        help="Retrieve relevant context",
    )

    query_parser.add_argument(
        "question",
        help="Natural-language retrieval query",
    )

    query_parser.add_argument(
        "--top-k",
        type=int,
        default=3,
        help="Number of chunks to retrieve",
    )

    query_parser.add_argument(
        "--doc-type",
        action="append",
        choices=["readme", "release_note", "hn_story"],
        help="Only search this document type (repeat for several)",
    )

    query_parser.add_argument(
        "--repo",
        action="append",
        metavar="OWNER/NAME",
        help="Only search this repository's documents (repeat for several)",
    )

    # -------------------------
    # Serve command
    # -------------------------
    serve_parser = subparsers.add_parser(
        "serve",
        help="Run the HTTP retrieval service (POST /retrieve, GET /health)",
    )

    serve_parser.add_argument(
        "--host",
        default="127.0.0.1",
    )

    serve_parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", 8001)),   # Cloud Run sets PORT
    )

    serve_parser.add_argument(
        "--no-warmup",
        action="store_true",
        help="Do not run a first query before listening (the model then loads on the first request)",
    )

    # -------------------------
    # Audit command
    # -------------------------
    audit_parser = subparsers.add_parser(
        "audit",
        help="Check every chunk of the index against the content rules (no query, no model; see audit.py)",
    )
    where = audit_parser.add_mutually_exclusive_group()
    where.add_argument("--chroma", metavar="DIR", help="Store folder (default: FOMO_CHROMA_PATH)")
    where.add_argument("--archive", metavar="FILE|gs://...",
                       help="A published index archive; unpacked into a temporary folder for the check")
    audit_parser.add_argument("--out", metavar="FILE", help="Also write the whole report as JSON")
    audit_parser.add_argument("--examples", type=int, default=15, metavar="N",
                              help="Documents listed per rule in the report (default 15)")

    args = parser.parse_args()

    if args.command == "audit":
        from rag.audit import main as audit_main

        raise SystemExit(audit_main(args))

    if args.command == "index":
        count = build_index(
            input_path=args.input,
            latest_releases=args.latest_releases,
        )

        print(
            f"Indexed {count} chunks."
        )

    elif args.command == "query":
        results = retrieve(
            query=args.question,
            top_k=args.top_k,
            doc_type=args.doc_type,
            repo_name=args.repo,
        )

        print(
            format_context(results)
        )

    elif args.command == "serve":
        serve(args)

    elif args.command == "publish-index":
        from rag import logs
        from rag.publish_index import publish_index

        logs.setup()
        manifest = publish_index(args.corpus, args.dest, latest_releases=args.latest_releases, work=args.work)
        print(f"Published {manifest['archive']} ({manifest['chunks']} chunks).")


def serve(args) -> None:
    import uvicorn

    from rag import logs
    from rag.api import create_app
    from rag.store import get_collection

    use_json = logs.setup()
    index_uri = os.environ.get("FOMO_RAG_INDEX_URI")
    if index_uri:   # Cloud Run: no mounted vector store, so download the published one first
        from rag.fetch_index import fetch_index
        from rag.store import get_chroma_path

        fetch_index(index_uri, get_chroma_path())
    collection = get_collection()
    if not args.no_warmup:
        # the first query loads the embedding model (and downloads it if the image has none).
        # Doing it here means a container that cannot embed never starts taking requests.
        collection.query(query_texts=["warm up"], n_results=1)
    # with JSON logs, uvicorn's own loggers (startup, access) go through the same JSON handler
    extra = {"log_config": None} if use_json else {}
    uvicorn.run(create_app(collection), host=args.host, port=args.port, **extra)


if __name__ == "__main__":
    main()