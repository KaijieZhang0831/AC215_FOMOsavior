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

    index_parser = subparsers.add_parser(
        "index",
        help="Chunk and index knowledge documents",
    )

    index_parser.add_argument(
        "--knowledge-dir",
        default="knowledge",
    )

    query_parser = subparsers.add_parser(
        "query",
        help="Retrieve relevant context",
    )

    query_parser.add_argument(
        "question",
    )

    query_parser.add_argument(
        "--top-k",
        type=int,
        default=3,
    )

    args = parser.parse_args()

    if args.command == "index":
        count = build_index(
            knowledge_dir=args.knowledge_dir
        )

        print(
            f"Indexed {count} chunks."
        )

    elif args.command == "query":
        results = retrieve(
            query=args.question,
            top_k=args.top_k,
        )

        print(
            format_context(results)
        )


if __name__ == "__main__":
    main()