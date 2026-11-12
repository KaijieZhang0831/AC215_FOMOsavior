from __future__ import annotations

import argparse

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

    args = parser.parse_args()

    if args.command == "index":
        count = build_index(
            input_path=args.input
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


if __name__ == "__main__":
    main()