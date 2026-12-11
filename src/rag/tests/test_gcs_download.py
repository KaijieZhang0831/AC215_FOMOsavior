"""fetch_index.gcs_download: a gs:// URI becomes bucket + object, streamed to the local file (fake GCS client)."""
from rag.fetch_index import gcs_download


class FakeClient:
    """Stands in for google.cloud.storage.Client: records the calls, "downloads" a few bytes."""

    calls = []

    def __init__(self, project=None):
        self.calls.append(("project", project))

    def bucket(self, name):
        self.calls.append(("bucket", name))
        return self

    def blob(self, name):
        self.calls.append(("blob", name))
        return self

    def download_to_filename(self, filename):
        self.calls.append(("download", filename))
        with open(filename, "wb") as f:
            f.write(b"archive bytes")


def test_the_uri_is_split_into_bucket_and_object_and_written_to_dest(tmp_path, monkeypatch):
    monkeypatch.setattr("google.cloud.storage.Client", FakeClient)
    monkeypatch.setattr(FakeClient, "calls", [])
    monkeypatch.setenv("GCP_PROJECT", "fomo-test")
    dest = tmp_path / "index.tar.gz"

    gcs_download("gs://bucket/rag/vector_db_20261112T230000Z.tar.gz", dest)

    assert FakeClient.calls == [("project", "fomo-test"), ("bucket", "bucket"),
                                ("blob", "rag/vector_db_20261112T230000Z.tar.gz"), ("download", str(dest))]
    assert dest.read_bytes() == b"archive bytes"


def test_without_gcp_project_the_client_uses_the_default_project(tmp_path, monkeypatch):
    monkeypatch.setattr("google.cloud.storage.Client", FakeClient)
    monkeypatch.setattr(FakeClient, "calls", [])
    monkeypatch.delenv("GCP_PROJECT", raising=False)

    gcs_download("gs://bucket/index.tar.gz", tmp_path / "index.tar.gz")

    assert FakeClient.calls[0] == ("project", None)
