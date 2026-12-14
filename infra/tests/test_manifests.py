"""The Kubernetes manifests (k8s/), rendered with `kubectl kustomize` exactly as they are applied, and checked
against the rules of the deployment and against the code they configure. No cluster is needed.

  local   k8s/overlays/local, what scripts/k8s_local.sh applies to a kind cluster
  gke     k8s/overlays/gke, what scripts/deploy_gke.sh applies to the GKE cluster
"""
from __future__ import annotations

import re
import subprocess
from functools import cache

import pytest
import yaml

from conftest import REAL_KUBECTL, ROOT

pytestmark = pytest.mark.skipif(not REAL_KUBECTL, reason="kubectl renders the manifests (kubectl kustomize)")

OVERLAYS = ("local", "gke")
SERVICES = {"agent-api": 8000, "rag-api": 8001, "frontend": 80}      # the ports the containers listen on
STACK = yaml.safe_load((ROOT / "infra/Pulumi.gke.yaml").read_text(encoding="utf-8"))["config"]
PROJECT, REGION = STACK["gcp:project"], STACK["gcp:region"]
BUCKET, REPOSITORY = STACK["fomosavior-gke:dataBucket"], STACK["fomosavior-gke:imageRepository"]


@cache
def render(overlay: str) -> list[dict]:
    done = subprocess.run([REAL_KUBECTL, "kustomize", f"k8s/overlays/{overlay}"], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr
    return [doc for doc in yaml.safe_load_all(done.stdout) if doc]


def kind(overlay: str, name: str) -> list[dict]:
    return [d for d in render(overlay) if d["kind"] == name]


def named(overlay: str, kind_: str, name: str) -> dict:
    found = [d for d in kind(overlay, kind_) if d["metadata"]["name"] == name]
    assert len(found) == 1, f"{kind_}/{name} in {overlay}: {len(found)}"
    return found[0]


def config(overlay: str, prefix: str) -> dict:
    """The data of the generated ConfigMap <prefix>-<hash>."""
    found = [d for d in kind(overlay, "ConfigMap") if re.fullmatch(re.escape(prefix) + r"-[a-z0-9]{10}", d["metadata"]["name"])]
    assert len(found) == 1, f"ConfigMap {prefix}-* in {overlay}: {[d['metadata']['name'] for d in found]}"
    return found[0]["data"]


def container(overlay: str, deployment: str) -> dict:
    (c,) = named(overlay, "Deployment", deployment)["spec"]["template"]["spec"]["containers"]
    return c


def pod(overlay: str, deployment: str) -> dict:
    return named(overlay, "Deployment", deployment)["spec"]["template"]["spec"]


# ---- shape -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("overlay", OVERLAYS)
def test_the_app_is_three_deployments_with_their_services_in_one_namespace(overlay):
    assert [n["metadata"]["name"] for n in kind(overlay, "Namespace")] == ["fomo"]
    assert {d["metadata"]["name"] for d in kind(overlay, "Deployment")} == set(SERVICES)
    assert {d["metadata"]["name"] for d in kind(overlay, "Service")} == set(SERVICES)
    for doc in render(overlay):
        if doc["kind"] != "Namespace":
            assert doc["metadata"]["namespace"] == "fomo", doc["metadata"]["name"]
    # nothing that would need more than this: no database, no queue, no GPU, no volume to manage
    allowed = {"Namespace", "ServiceAccount", "ConfigMap", "Service", "Deployment", "NetworkPolicy",
               "PodDisruptionBudget"}
    assert {d["kind"] for d in render(overlay)} == allowed


@pytest.mark.parametrize("overlay", OVERLAYS)
@pytest.mark.parametrize("name, port", SERVICES.items())
def test_ports_agree_from_the_service_to_the_container_to_the_command(overlay, name, port):
    c = container(overlay, name)
    assert c["ports"] == [{"name": "http", "containerPort": port}]
    (service_port,) = named(overlay, "Service", name)["spec"]["ports"]
    assert (service_port["port"], service_port["targetPort"]) == (port, "http")
    assert named(overlay, "Service", name)["spec"]["selector"] == {"app": name}
    if name != "frontend":      # the port the service is told to listen on is the one the manifest declares
        words = " ".join(c.get("args", []))
        assert f"--port {port}" in words and "--host 0.0.0.0" in words


def test_the_ports_are_the_ones_docker_compose_uses_for_the_same_images():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    assert compose["agent-api"]["command"] == container("gke", "agent-api")["args"]
    assert compose["rag-api"]["command"] == container("gke", "rag-api")["args"]
    assert compose["frontend"]["ports"] == ["${FRONTEND_PORT:-3000}:80"]


# ---- what is reachable from outside ----------------------------------------------------------------------

@pytest.mark.parametrize("overlay, entry", [("local", "NodePort"), ("gke", "LoadBalancer")])
def test_the_frontend_is_the_only_way_in(overlay, entry):
    types = {s["metadata"]["name"]: s["spec"]["type"] for s in kind(overlay, "Service")}
    assert types == {"agent-api": "ClusterIP", "rag-api": "ClusterIP", "frontend": entry}
    assert not kind(overlay, "Ingress")
    for name in SERVICES:
        spec = pod(overlay, name)
        assert not spec.get("hostNetwork") and not any("hostPort" in p for p in container(overlay, name)["ports"])


def test_on_gke_the_callers_address_reaches_nginx_which_the_request_limits_rely_on():
    assert named("gke", "Service", "frontend")["spec"]["externalTrafficPolicy"] == "Local"


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_network_policies_let_only_the_frontend_reach_the_agent_and_only_the_agent_reach_retrieval(overlay):
    def rule(name):
        spec = named(overlay, "NetworkPolicy", name)["spec"]
        (ingress,) = spec["ingress"]
        (source,) = ingress["from"]
        (port,) = ingress["ports"]
        return spec["podSelector"]["matchLabels"], spec["policyTypes"], source["podSelector"]["matchLabels"], port["port"]

    assert rule("agent-api-from-frontend") == ({"app": "agent-api"}, ["Ingress"], {"app": "frontend"}, 8000)
    assert rule("rag-api-from-agent") == ({"app": "rag-api"}, ["Ingress"], {"app": "agent-api"}, 8001)
    assert len(kind(overlay, "NetworkPolicy")) == 2            # and none that opens the frontend's pods


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_nginx_forwards_four_requests_of_the_api_and_nothing_else(overlay):
    conf = config(overlay, "frontend-nginx")["default.conf"]
    assert re.findall(r"proxy_pass\s+(\S+);", conf) == ["http://agent_api/ask", "http://agent_api/feedback",
                                                        "http://agent_api/sessions/$1", "http://agent_api/health"]
    assert re.search(r"upstream agent_api \{\s*server agent-api:8000;\s*\}", conf)       # the Service's name and port
    assert "rag-api" not in "\n".join(line for line in conf.splitlines() if not line.lstrip().startswith("#"))
    for location, method in (("= /api/ask", "POST"), ("= /api/feedback", "POST"),
                             ('~ "^/api/sessions/([A-Za-z0-9_-]{1,64})$"', "DELETE"),
                             ("= /api/health", "GET")):
        header = f"location {location} {{"
        inside = conf[conf.index(header) + len(header):]
        assert re.match(r"\s*limit_except " + method + r" \{ deny all; \}", inside), location
    assert re.search(r"location /api/ \{\s*return 404;\s*\}", conf)         # /docs, /openapi.json, anything else
    assert "client_max_body_size 16k;" in conf
    # the limiter's client is the address nginx saw, appended last: a caller cannot choose it
    assert conf.count("proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;") == 3
    # only the trends page may be framed, and only by the same address (the main page shows it at its foot)
    assert conf.count("X-Frame-Options SAMEORIGIN") == 1 and "location = /trends.html" in conf
    assert conf.count("X-Frame-Options DENY") == 2
    assert "location = /healthz" in conf and 'return 200 "ok\\n";' in conf


# ---- which model answers -----------------------------------------------------------------------------------

@pytest.mark.parametrize("overlay", OVERLAYS)
def test_the_agent_does_not_start_without_a_stated_model_setting(overlay):
    refs = container(overlay, "agent-api")["envFrom"]
    llm = [r["configMapRef"] for r in refs if r["configMapRef"]["name"].startswith("agent-llm")]
    assert len(llm) == 1 and not llm[0].get("optional")
    assert not [e for e in container(overlay, "agent-api").get("env", []) if e["name"] == "FOMO_LLM"]


def test_the_local_overlay_is_fixed_to_the_fake_llm():
    assert config("local", "agent-llm") == {"FOMO_LLM": "fake"}
    assert "FOMO_LLM" not in config("local", "agent-api")


def test_no_file_of_the_gke_overlay_can_switch_a_model_on():
    """On GKE the ConfigMap agent-llm is the cluster's own, created with `fake` by the deploy script. If any
    manifest set FOMO_LLM, a merge to main could switch the real model on, or back on."""
    for doc in render("gke"):
        assert "FOMO_LLM" not in yaml.safe_dump(doc), f"{doc['kind']}/{doc['metadata']['name']}"
    assert not [d for d in kind("gke", "ConfigMap") if d["metadata"]["name"].startswith("agent-llm")]
    (ref,) = [r["configMapRef"]["name"] for r in container("gke", "agent-api")["envFrom"] if "llm" in r["configMapRef"]["name"]]
    assert ref == "agent-llm"                                    # the plain name the deploy script creates


def test_no_manifest_file_names_a_real_provider_as_the_setting():
    for path in (ROOT / "k8s").rglob("*"):
        if path.is_file() and path.suffix in (".yaml", ".env"):
            for line in path.read_text(encoding="utf-8").splitlines():
                code = line.split("#", 1)[0]
                assert not re.search(r"FOMO_LLM\s*[:=]\s*\"?(vertex|gemini|openai)", code), f"{path}: {line}"


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_no_credential_is_in_a_manifest(overlay):
    assert not kind(overlay, "Secret")
    text = yaml.safe_dump_all(render(overlay))
    for word in ("GOOGLE_APPLICATION_CREDENTIALS", "GEMINI_API_KEY", "private_key", "BEGIN PRIVATE KEY"):
        assert word not in text
    keys = [e for e in container(overlay, "agent-api").get("env", []) if "valueFrom" in e]
    assert [(e["name"], e["valueFrom"]["secretKeyRef"]["optional"]) for e in keys] == [("OPENAI_API_KEY", True)]
    for name in SERVICES:
        assert pod(overlay, name)["automountServiceAccountToken"] is False
        # and the service account itself says so, for any pod that might use it without saying it again
        assert named(overlay, "ServiceAccount", name)["automountServiceAccountToken"] is False


# ---- request limits ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("overlay", OVERLAYS)
def test_the_request_limits_are_on_whatever_the_model_setting_is(overlay):
    data = config(overlay, "agent-api")
    for key in ("FOMO_RATE_PER_CLIENT", "FOMO_RATE_GLOBAL", "FOMO_DAILY_CAP"):
        assert int(data[key]) > 0, key
    assert data["FOMO_FORWARDED_HOPS"] == "1"                 # one trusted proxy: the frontend's nginx
    assert named(overlay, "Deployment", "agent-api")["spec"]["replicas"] == 1   # the limits count per process


def test_the_gke_limits_are_the_ones_the_limiter_documents():
    data = config("gke", "agent-api")
    assert (data["FOMO_RATE_PER_CLIENT"], data["FOMO_RATE_GLOBAL"], data["FOMO_DAILY_CAP"]) == ("10", "30", "200")
    source = (ROOT / "src/agent/agent/ratelimit.py").read_text(encoding="utf-8")
    assert 'DEFAULTS = {"FOMO_RATE_PER_CLIENT": 10, "FOMO_RATE_GLOBAL": 30, "FOMO_DAILY_CAP": 200}' in source


# ---- settings are ones the code reads ----------------------------------------------------------------------

@pytest.mark.parametrize("overlay", OVERLAYS)
@pytest.mark.parametrize("service, package", [("agent-api", "src/agent/agent"), ("rag-api", "src/rag/rag")])
def test_every_setting_is_a_variable_the_service_reads(overlay, service, package):
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / package).glob("*.py"))
    for key in config(overlay, service):
        assert re.search(r"[\"']" + key + r"[\"']", source), f"{key} is set for {service} but nothing in {package} reads it"


def test_the_agent_finds_the_retrieval_service_by_its_service_name():
    for overlay in OVERLAYS:
        assert config(overlay, "agent-api")["FOMO_RETRIEVER_URL"] == "http://rag-api:8001"
    assert config("gke", "agent-api")["FOMO_RETRIEVER"] == "hybrid"
    assert config("local", "agent-api")["FOMO_RETRIEVER"] == "http"


# ---- GKE: data, identity, images -------------------------------------------------------------------------

def test_gke_data_comes_from_the_projects_bucket_into_the_pods_own_volume():
    agent, rag = config("gke", "agent-api"), config("gke", "rag-api")
    assert agent["FOMO_DATA_BUCKET"] == f"gs://{BUCKET}/serving"
    assert agent["GCP_PROJECT"] == rag["GCP_PROJECT"] == PROJECT
    assert re.fullmatch(rf"gs://{BUCKET}/rag/vector_db_\d{{8}}T\d{{6}}Z\.tar\.gz", rag["FOMO_RAG_INDEX_URI"])
    # where the downloads land is the emptyDir each pod mounts
    assert agent["FOMO_DB_PATH"] == "/app/data/fomo.duckdb" and agent["FOMO_CORPUS_DIR"] == "/app/data"
    assert container("gke", "agent-api")["volumeMounts"] == [{"name": "data", "mountPath": "/app/data"}]
    assert rag["FOMO_CHROMA_PATH"] == "/app/vector_db"
    assert container("gke", "rag-api")["volumeMounts"] == [{"name": "vector-db", "mountPath": "/app/vector_db"}]
    for name in ("agent-api", "rag-api"):
        (volume,) = pod("gke", name)["volumes"]
        assert volume["emptyDir"] == {}              # nothing shared between pods, nothing to write back


def test_gke_identities_are_the_ones_the_pulumi_program_creates():
    source = (ROOT / "infra/fomo_infra/stack.py").read_text(encoding="utf-8")
    for ksa, account in (("agent-api", "fomo-gke-agent"), ("rag-api", "fomo-gke-rag")):
        annotations = named("gke", "ServiceAccount", ksa)["metadata"]["annotations"]
        assert annotations == {"iam.gke.io/gcp-service-account": f"{account}@{PROJECT}.iam.gserviceaccount.com"}
        assert f'"{account}"' in source
        assert pod("gke", ksa)["serviceAccountName"] == ksa
    assert "annotations" not in named("gke", "ServiceAccount", "frontend")["metadata"]   # it calls nothing but the agent
    for ksa in SERVICES:
        assert "annotations" not in named("local", "ServiceAccount", ksa)["metadata"]


def test_gke_images_come_from_the_projects_repository_and_wait_for_a_commit():
    for name, image in (("agent-api", "agent"), ("rag-api", "rag"), ("frontend", "frontend-k8s")):
        assert container("gke", name)["image"] == f"{REGION}-docker.pkg.dev/{PROJECT}/{REPOSITORY}/{image}:GIT_SHA"


def test_the_gke_page_is_not_the_image_the_cloud_run_script_pushes():
    """scripts/deploy_cloudrun.sh pushes <repository>/frontend:<commit> with the Cloud Run API's address built
    into the page. The deploy script does not rebuild an image that exists, so under that name the cluster
    could serve a page that calls the Cloud Run API (a real model) instead of /api on its own address."""
    cloud_run = (ROOT / "scripts/deploy_cloudrun.sh").read_text(encoding="utf-8")
    assert "$IMAGES/frontend:$TAG" in cloud_run                # the name to stay away from
    image = container("gke", "frontend")["image"]
    assert not image.endswith("/frontend:GIT_SHA") and image.endswith("/frontend-k8s:GIT_SHA")
    script = (ROOT / "scripts/deploy_gke.sh").read_text(encoding="utf-8")
    assert "PAGE_IMAGE=frontend-k8s" in script                 # what the script builds is what the manifest names


# ---- local: the same start as the compose demo -----------------------------------------------------------

def test_the_local_agent_starts_exactly_like_the_compose_demo():
    demo = yaml.safe_load((ROOT / "docker-compose.demo.yml").read_text(encoding="utf-8"))["services"]["agent-api"]
    c = container("local", "agent-api")
    assert c["command"] == demo["entrypoint"]
    (compose_command,) = demo["command"]
    (local_command,) = c["args"]
    assert " ".join(local_command.split()) == " ".join(compose_command.replace("$$", "$").split())
    data = config("local", "agent-api")
    assert data["FOMO_DB_PATH"] == demo["environment"]["FOMO_DB_PATH"]
    assert data["FOMO_TODAY"] == demo["environment"]["FOMO_TODAY"]
    for key in ("FOMO_DATA_BUCKET", "GCP_PROJECT", "LLM_MODEL"):
        assert key not in data                                 # nothing that points at a cloud
    # the schema `fake-db` needs is mounted where it looks for it, as compose mounts it
    mount = [m for m in c["volumeMounts"] if m["name"] == "fixtures"][0]
    assert mount["mountPath"] == "/app/src/corpus/corpus/metrics_schema.sql" and mount["subPath"] == "metrics_schema.sql"
    assert (ROOT / "src/corpus/corpus/metrics_schema.sql").is_file()


def test_the_local_index_is_built_from_the_sample_documents_before_the_service_starts():
    (init,) = pod("local", "rag-api")["initContainers"]
    assert init["args"] == ["index", "--input", "/fixtures/docs.sample.jsonl"]
    assert init["image"] == container("local", "rag-api")["image"] == "fomo-local/rag:dev"
    assert {"name": "vector-db", "mountPath": "/app/vector_db"} in init["volumeMounts"]
    assert (ROOT / "src/rag/tests/fixtures/docs.sample.jsonl").is_file()
    assert "initContainers" not in pod("gke", "rag-api")
    script = (ROOT / "scripts/k8s_local.sh").read_text(encoding="utf-8")
    assert "--from-file=metrics_schema.sql=src/corpus/corpus/metrics_schema.sql" in script
    assert "--from-file=docs.sample.jsonl=src/rag/tests/fixtures/docs.sample.jsonl" in script


# ---- probes, rollouts, resources -------------------------------------------------------------------------

@pytest.mark.parametrize("overlay", OVERLAYS)
def test_no_probe_can_reach_a_model(overlay):
    for name in SERVICES:
        c = container(overlay, name)
        for probe in ("startupProbe", "readinessProbe", "livenessProbe"):
            text = yaml.safe_dump(c.get(probe, {}))
            assert "/ask" not in text and "/retrieve" not in text, f"{name} {probe}"
    for name, path in (("agent-api", "/health"), ("rag-api", "/health"), ("frontend", "/healthz")):
        c = container(overlay, name)
        assert c["readinessProbe"]["httpGet"]["path"] == c["livenessProbe"]["httpGet"]["path"] == path
    # the two paths are status only: GET /health of agent-api builds its answer without calling the model
    api = (ROOT / "src/agent/agent/api.py").read_text(encoding="utf-8")
    health = api[api.index('@app.get("/health")'):api.index('@app.post("/ask"')]
    assert "workflow" not in health and "llm(" not in health and "complete(" not in health


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_a_pod_counts_as_started_only_with_its_data(overlay):
    agent = " ".join(container(overlay, "agent-api")["startupProbe"]["exec"]["command"])
    assert "127.0.0.1:8000/health" in agent and "db_exists" in agent
    rag = " ".join(container(overlay, "rag-api")["startupProbe"]["exec"]["command"])
    assert "127.0.0.1:8001/health" in rag and "'ok'" in rag and "chunks" in rag


@pytest.mark.parametrize("name, minutes", [("agent-api", 10), ("rag-api", 15)])
def test_a_slow_start_is_given_time_and_is_not_reported_as_a_failed_rollout(name, minutes):
    probe = container("gke", name)["startupProbe"]
    budget = probe["periodSeconds"] * probe["failureThreshold"]
    assert budget >= minutes * 60
    assert named("gke", "Deployment", name)["spec"]["progressDeadlineSeconds"] > budget


@pytest.mark.parametrize("overlay", OVERLAYS)
@pytest.mark.parametrize("name", SERVICES)
def test_a_rollout_keeps_the_old_pod_until_the_new_one_is_ready(overlay, name):
    strategy = named(overlay, "Deployment", name)["spec"]["strategy"]
    assert strategy == {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}}
    # and a pod that stops serves a little longer, until nothing is sent to it any more
    seconds = "30" if (overlay, name) == ("gke", "frontend") else "5"
    assert container(overlay, name)["lifecycle"]["preStop"]["exec"]["command"] == ["sleep", seconds]


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_an_eviction_cannot_take_the_only_pod_of_agent_api_or_rag_api(overlay):
    """A rolling update starts the new pod first. An eviction does not: a node that the autoscaler empties, or
    that is drained, loses its pods before their replacements start. For a Deployment of one pod that is an
    outage, and for agent-api the end of every conversation, so each of the two has a budget that leaves no
    pod to evict (k8s/base/disruption-budgets.yaml; what was seen on GKE: docs/deployment.md, section 10)."""
    budgets = {b["metadata"]["name"]: b for b in kind(overlay, "PodDisruptionBudget")}
    assert set(budgets) == {"agent-api", "rag-api"}
    for name, budget in budgets.items():
        deployment = named(overlay, "Deployment", name)
        assert budget["apiVersion"] == "policy/v1"
        assert budget["spec"] == {"minAvailable": 1, "selector": {"matchLabels": {"app": name}}}
        # it counts the pods of that Deployment: the same selector, in the same namespace
        assert budget["spec"]["selector"] == deployment["spec"]["selector"]
        assert budget["metadata"]["namespace"] == deployment["metadata"]["namespace"]
        # "at least 1" protects a pod only while it is the only one: of two replicas, one could be evicted
        assert deployment["spec"]["replicas"] == 1


@pytest.mark.parametrize("overlay", OVERLAYS)
def test_a_budget_selects_the_pods_of_its_own_deployment_and_no_others(overlay):
    """A selector that matched nothing would be accepted by the cluster and protect nothing; one that also
    matched another Deployment's pods would count them as its own, and "at least 1" would then be met by them."""
    pods = {name: named(overlay, "Deployment", name)["spec"]["template"]["metadata"]["labels"] for name in SERVICES}
    for budget in kind(overlay, "PodDisruptionBudget"):
        wanted = budget["spec"]["selector"]["matchLabels"]
        selected = [name for name, labels in pods.items() if wanted.items() <= labels.items()]
        assert selected == [budget["metadata"]["name"]]


def test_on_gke_a_frontend_pod_outlasts_the_load_balancers_health_check_before_it_stops():
    """The load balancer sends new connections to a node until its health check has failed often enough:
    about 24 seconds for the load balancer this Service gets before GKE 1.37 (3 checks, 8 seconds apart, in
    GKE's open-source controller). A pod that stops listening earlier drops requests on every scale-down."""
    spec = pod("gke", "frontend")
    command = container("gke", "frontend")["lifecycle"]["preStop"]["exec"]["command"]
    assert command[0] == "sleep" and int(command[1]) >= 24 + 5
    assert spec["terminationGracePeriodSeconds"] >= int(command[1]) + 20      # and time to finish open requests
    # the local cluster has no load balancer in front and keeps the short wait that was measured there
    assert container("local", "frontend")["lifecycle"]["preStop"]["exec"]["command"] == ["sleep", "5"]
    assert "terminationGracePeriodSeconds" not in pod("local", "frontend")


@pytest.mark.parametrize("overlay", OVERLAYS)
@pytest.mark.parametrize("name", SERVICES)
def test_every_container_states_what_it_needs_and_gains_no_privilege(overlay, name):
    containers = [container(overlay, name), *pod(overlay, name).get("initContainers", [])]
    for c in containers:
        for side in ("requests", "limits"):
            assert {"cpu", "memory"} <= set(c["resources"][side]), f"{c['name']} {side}"
        assert c["securityContext"]["allowPrivilegeEscalation"] is False
        assert not c["securityContext"].get("privileged")
    assert pod(overlay, name)["securityContext"]["seccompProfile"] == {"type": "RuntimeDefault"}


def test_gke_requests_fit_autopilot():
    """Autopilot bills requests, wants limits equal to them, and gives a pod at most 10 GiB of ephemeral storage."""
    def gib(text: str) -> float:
        return float(text[:-2]) * {"Gi": 1, "Mi": 1 / 1024}[text[-2:]]

    for name in SERVICES:
        resources = container("gke", name)["resources"]
        assert resources["requests"] == resources["limits"], name
        assert gib(resources["requests"].get("ephemeral-storage", "0Gi")) <= 10
    assert container("gke", "agent-api")["resources"]["requests"]["memory"] == "4Gi"     # as on Cloud Run
    assert named("gke", "Deployment", "rag-api")["spec"]["replicas"] == 1
