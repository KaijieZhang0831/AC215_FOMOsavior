"""The stack's settings (Pulumi.<stack>.yaml), read once and checked before anything is declared."""
from __future__ import annotations

import re
from dataclasses import dataclass

# The Kubernetes service accounts of k8s/base that get a Google identity (k8s/overlays/gke/workload-identity.yaml).
AGENT_KSA = "agent-api"
RAG_KSA = "rag-api"

_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_BRANCH = re.compile(r"^[A-Za-z0-9_./-]+$")
_NAME = re.compile(r"^[a-z]([a-z0-9-]{0,38}[a-z0-9])?$")


@dataclass(frozen=True)
class Settings:
    project: str
    region: str
    cluster: str = "fomo"
    namespace: str = "fomo"
    data_bucket: str = ""
    image_repository: str = "fomo"
    vertex_access: bool = False
    github_repository: str = ""      # "owner/name"; empty: no deployment identity for GitHub Actions
    deploy_branch: str = "main"

    def __post_init__(self) -> None:
        if not _PROJECT_ID.match(self.project):
            raise ValueError(f"gcp:project {self.project!r} is not a Google Cloud project id")
        if not self.region:
            raise ValueError("gcp:region is not set")
        for label, value in (("cluster", self.cluster), ("namespace", self.namespace)):
            if not _NAME.match(value):
                raise ValueError(f"{label} {value!r} must be lower-case letters, digits and dashes")
        if not self.data_bucket or self.data_bucket.startswith("gs://") or "/" in self.data_bucket:
            raise ValueError(f"dataBucket {self.data_bucket!r} must be a bucket name, without gs:// or a path")
        if self.github_repository and not _REPOSITORY.match(self.github_repository):
            raise ValueError(f"githubRepository {self.github_repository!r} must look like owner/name")
        # the two values below end up inside an access condition, so nothing but a plain name may pass
        if not _BRANCH.match(self.deploy_branch):
            raise ValueError(f"deployBranch {self.deploy_branch!r} is not a branch name")

    @classmethod
    def from_config(cls) -> Settings:
        import pulumi

        gcp, own = pulumi.Config("gcp"), pulumi.Config()
        return cls(
            project=gcp.require("project"),
            region=gcp.require("region"),
            cluster=own.get("cluster") or "fomo",
            namespace=own.get("namespace") or "fomo",
            data_bucket=own.require("dataBucket"),
            image_repository=own.get("imageRepository") or "fomo",
            vertex_access=own.get_bool("vertexAccess") or False,
            github_repository=own.get("githubRepository") or "",
            deploy_branch=own.get("deployBranch") or "main",
        )

    def workload_member(self, ksa: str) -> str:
        """The IAM member that stands for one Kubernetes service account of the cluster's namespace."""
        return f"serviceAccount:{self.project}.svc.id.goog[{self.namespace}/{ksa}]"
