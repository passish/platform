"""BC11 environment leases against PostgreSQL and the real #44 admission service (#49).

Each test gets a fresh random database on an explicitly configured loopback server.
Provisioning is synthetic: ``Cluster`` holds resource references labelled with a lease
identity. The provisioner writes and deletes them; the inventory reads them on its own,
so a destroy that reports success without removing anything is still caught. Nothing
contacts Kubernetes; see ``experiments/v003-jobs`` for cluster runs.
"""

from collections.abc import Generator
from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from passish_api.adapters.environment_postgres import PostgresEnvironmentStore
from passish_api.application.admission import Readiness
from passish_api.application.environment import (
    EnvironmentBusy,
    EnvironmentService,
    EnvironmentSettings,
    Probe,
    ProvisioningFailed,
    ResourceIdentity,
)
from passish_api.application.registration_contract import ContractError
from passish_api.domain.environment import LeaseState, ReleaseCause
from passish_api.domain.mission import MissionScope

from tests.postgres_support import Database, provision_database
from tests.test_admission_postgres import World, m, res

DIGEST = "sha256:" + "b" * 64
CLEANUP = res(worker_slots=1)


class Cluster:
    """Synthetic resources keyed by reference, each labelled with its lease."""

    def __init__(self) -> None:
        self.resources: dict[str, str] = {}
        self.ready = True
        self.dataset = "d1"
        self.fail_provision = False
        self.fail_reset = False
        self.stuck: set[str] = set()  # Survive destroy while destroy reports success.
        self.calls: list[tuple[str, str]] = []


class Provisioner:
    def __init__(self, cluster: Cluster) -> None:
        self.cluster = cluster

    def provision(self, identity: ResourceIdentity) -> None:
        self.cluster.calls.append(("provision", identity.lease_id))
        for kind in ("Namespace", "Deployment"):
            self.cluster.resources[f"{kind}/{identity.lease_id}"] = identity.lease_id
        if self.cluster.fail_provision:
            raise ProvisioningFailed("synthetic migration failure")

    def probe(self, identity: ResourceIdentity) -> Probe:
        self.cluster.calls.append(("probe", identity.lease_id))
        if not self.cluster.ready:
            return Probe(False, {}, "readiness endpoint not ready")
        return Probe(
            True,
            {
                "target_revision": "r7",
                "artifact_digest": DIGEST,
                "dataset_revision": self.cluster.dataset,
            },
        )

    def reset(self, identity: ResourceIdentity) -> None:
        self.cluster.calls.append(("reset", identity.lease_id))
        if self.cluster.fail_reset:
            raise ProvisioningFailed("synthetic reset failure")

    def destroy(self, identity: ResourceIdentity) -> None:
        self.cluster.calls.append(("destroy", identity.lease_id))
        for ref, owner in list(self.cluster.resources.items()):
            if owner == identity.lease_id and ref not in self.cluster.stuck:
                del self.cluster.resources[ref]


class Inventory:
    def __init__(self, cluster: Cluster) -> None:
        self.cluster = cluster

    def owned(self, identity: ResourceIdentity) -> frozenset[str]:
        return frozenset(r for r, o in self.cluster.resources.items() if o == identity.lease_id)


class Env:
    def __init__(self, world: World) -> None:
        self.world = world
        self.cluster = Cluster()
        self.settings = EnvironmentSettings(readiness_timeout=timedelta(minutes=2))
        self.service = self.make()
        admitted = world.admit(world.shop, "env-mission", world.work(world.shop), fresh=True)
        self.mission = UUID(m(admitted).ref.mission_id)
        self.environment = world.env[world.shop]

    def make(self) -> EnvironmentService:
        return EnvironmentService(
            PostgresEnvironmentStore(self.world.database.runtime_url),
            Provisioner(self.cluster),
            Inventory(self.cluster),
            self.world.make_service(),
            self.settings,
            self.world.clock,
        )

    def acquire(self, key: str = "op-1", holder: str = "holder-a", product: UUID | None = None):
        product = product or self.world.shop
        return self.service.acquire(
            self.world.org_of(product),
            product,
            self.mission,
            self.world.env[product],
            key,
            holder,
            timedelta(minutes=10),
            CLEANUP,
        )

    def provision(self, lease_id: str):
        return self.service.provision(self.world.org, self.world.shop, lease_id)

    def readiness(self) -> Readiness | None:
        with self.world.service.store.transaction() as tx:
            return tx.readiness(
                MissionScope(str(self.world.org), str(self.world.shop)), str(self.environment)
            )

    def cleanup_holds(self, status: str = "active") -> int:
        return self.world.count(
            "reservations",
            "assignment_id IS NULL AND document->>'purpose' = 'cleanup' "
            "AND document->>'status' = %s",
            (status,),
        )

    def log(self, event: str) -> int:
        return self.world.count("environment_log", "event_type = %s", (event,))


@pytest.fixture
def database() -> Generator[Database]:
    with provision_database() as provisioned:
        yield provisioned


@pytest.fixture
def env(database: Database) -> Env:
    return Env(World(database))


def test_acquire_funds_cleanup_and_readiness_follows_an_observed_probe(env: Env):
    lease = env.acquire()
    assert lease.state is LeaseState.PROVISIONING and lease.generation == 1
    assert env.cleanup_holds() == 1
    before = env.readiness()
    assert before is not None and not before.ready  # Withdrawn until observed.
    ready = env.provision(lease.lease_id)
    assert ready.state is LeaseState.READY and ready.fingerprint is not None
    recorded = env.readiness()
    assert recorded is not None and recorded.ready
    assert (recorded.target_revision, recorded.fingerprint) == ("r7", ready.fingerprint.digest)
    assert recorded.valid_until == ready.expires_at
    assert env.log("environment.ready") == 1
    # Admission now dispatches against the observed environment.
    env.world.enqueue(env.world.queue(env.world.admit(env.world.shop, "after-ready", fresh=True)))
    assert env.world.claim("shop") is not None


def test_repeated_acquire_replays_and_another_holder_is_refused(env: Env):
    lease = env.acquire()
    assert env.acquire().lease_id == lease.lease_id
    assert env.cleanup_holds() == 1  # The replay released its provisional hold.
    with pytest.raises(EnvironmentBusy):
        env.acquire("op-2", "holder-b")
    assert env.cleanup_holds() == 1
    with pytest.raises(ContractError):
        env.service.release(env.world.org, env.world.shop, lease.lease_id, 1, "holder-b")


def test_readiness_timeout_cleans_up_and_returns_the_hold_once(env: Env):
    env.cluster.ready = False
    lease = env.provision(env.acquire().lease_id)
    assert lease.state is LeaseState.PROVISIONING
    env.world.clock.advance(minutes=3)
    failed = env.service.check_readiness(env.world.org, env.world.shop, lease.lease_id)
    assert failed.state is LeaseState.RELEASED and failed.cause is ReleaseCause.READINESS_FAILED
    assert env.cluster.resources == {}
    assert env.cleanup_holds() == 0 and env.cleanup_holds("released") == 1
    readiness = env.readiness()
    assert readiness is not None and not readiness.ready
    # Released: a new holder gets the next generation.
    assert env.acquire("op-2", "holder-b").generation == 2


def test_provisioning_failure_after_partial_creation_still_cleans_up(env: Env):
    env.cluster.fail_provision = True
    lease = env.provision(env.acquire().lease_id)
    assert lease.state is LeaseState.RELEASED and lease.cause is ReleaseCause.PROVISIONING_FAILED
    assert env.cluster.resources == {}


def test_a_destroy_that_lies_leaves_an_actionable_orphan_until_inventory_is_empty(env: Env):
    lease = env.provision(env.acquire().lease_id)
    env.cluster.stuck.add(f"Deployment/{lease.lease_id}")
    released = env.service.release(env.world.org, env.world.shop, lease.lease_id, 1, "holder-a")
    assert released.state is LeaseState.ORPHANED
    (report,) = env.service.orphans(env.world.org, env.world.shop)
    assert report.remaining == (f"Deployment/{lease.lease_id}",)
    assert (report.owner, report.attempts, report.cause) == (
        "environment-operations",
        1,
        ReleaseCause.RELEASED,
    )
    assert report.retry_at == env.world.clock.now + env.settings.orphan_retry
    assert env.log("environment.cleanup_failed") == 1
    assert env.cleanup_holds() == 1  # Not returned while resources remain.
    with pytest.raises(EnvironmentBusy):
        env.acquire("op-2", "holder-b")
    # Not yet due: the sweep leaves it alone.
    assert env.service.sweep() == []
    env.world.clock.advance(minutes=6)
    env.cluster.stuck.clear()
    (swept,) = env.service.sweep()
    assert swept.state is LeaseState.RELEASED
    assert env.service.orphans(env.world.org, env.world.shop) == []
    assert env.cleanup_holds() == 0 and env.cleanup_holds("released") == 1
    assert env.service.sweep() == []


def test_an_unavailable_inventory_is_never_read_as_removed(env: Env):
    lease = env.provision(env.acquire().lease_id)

    class Broken:
        def owned(self, identity: ResourceIdentity) -> frozenset[str]:
            raise TimeoutError("inventory timed out")

    env.service.inventory = Broken()
    released = env.service.release(env.world.org, env.world.shop, lease.lease_id, 1, "holder-a")
    assert released.state is LeaseState.ORPHANED and released.orphan is not None
    assert any(ref.startswith("inventory-unavailable") for ref in released.orphan.remaining)


def test_renewal_and_ttl_cannot_outlive_the_funded_cleanup_window(env: Env):
    with pytest.raises(ContractError):
        env.service.acquire(
            env.world.org,
            env.world.shop,
            env.mission,
            env.environment,
            "too-long",
            "holder-a",
            env.settings.max_lease + timedelta(seconds=1),
            CLEANUP,
        )
    lease = env.provision(env.acquire().lease_id)
    limit = lease.acquired_at + env.settings.max_lease
    with pytest.raises(ContractError):
        env.service.renew(
            env.world.org, env.world.shop, lease.lease_id, 1, "holder-a", limit + timedelta(1)
        )
    renewed = env.service.renew(env.world.org, env.world.shop, lease.lease_id, 1, "holder-a", limit)
    assert renewed.expires_at == limit
    recorded = env.readiness()
    assert recorded is not None and recorded.valid_until == limit


def test_a_readiness_write_that_loses_a_race_is_withdrawn(env: Env):
    lease = env.provision(env.acquire().lease_id)
    assert lease.state is LeaseState.READY
    # A late publisher re-announces readiness after the lease was released.
    released = env.service.release(env.world.org, env.world.shop, lease.lease_id, 1, "holder-a")
    env.service._publish(MissionScope(str(env.world.org), str(env.world.shop)), lease)
    recorded = env.readiness()
    assert released.state is LeaseState.RELEASED
    assert recorded is not None and not recorded.ready


def test_expiry_withdraws_readiness_so_dispatch_fails_closed(env: Env):
    lease = env.provision(env.acquire().lease_id)
    env.world.enqueue(env.world.queue(env.world.admit(env.world.shop, "expiring", fresh=True)))
    env.world.clock.advance(minutes=11)
    # Even before the sweep, admission refuses: readiness expired with the lease.
    assert env.world.claim("shop") is None
    with pytest.raises(ContractError):
        env.service.renew(
            env.world.org, env.world.shop, lease.lease_id, 1, "holder-a", env.world.clock.now
        )
    (swept,) = env.service.sweep()
    assert swept.state is LeaseState.RELEASED and swept.cause is ReleaseCause.EXPIRED
    assert env.log("environment.expired") == 1
    readiness = env.readiness()
    assert readiness is not None and not readiness.ready


def test_reset_changes_the_fingerprint_and_a_failed_reset_cleans_up(env: Env):
    lease = env.provision(env.acquire().lease_id)
    assert lease.fingerprint is not None
    env.cluster.dataset = "d2"
    reset = env.service.reset(env.world.org, env.world.shop, lease.lease_id, 1, "holder-a")
    assert reset.state is LeaseState.READY and reset.fingerprint is not None
    assert reset.fingerprint.digest != lease.fingerprint.digest
    recorded = env.readiness()
    assert recorded is not None and recorded.fingerprint == reset.fingerprint.digest
    with pytest.raises(ContractError):  # A stale generation cannot reset.
        env.service.reset(env.world.org, env.world.shop, lease.lease_id, 2, "holder-a")
    env.cluster.fail_reset = True
    failed = env.service.reset(env.world.org, env.world.shop, lease.lease_id, 1, "holder-a")
    assert failed.state is LeaseState.RELEASED and failed.cause is ReleaseCause.RESET_FAILED


def test_equal_lease_requests_in_another_organization_stay_isolated(env: Env):
    world = env.world
    mine = env.acquire()
    other_mission = UUID(m(world.admit(world.shop2, "other", fresh=True)).ref.mission_id)
    theirs = env.service.acquire(
        world.org2,
        world.shop2,
        other_mission,
        world.env[world.shop2],
        "op-1",
        "holder-a",
        timedelta(minutes=10),
        CLEANUP,
    )
    assert theirs.generation == 1 and theirs.lease_id != mine.lease_id
    # A lease ID is not visible from another scope.
    with pytest.raises(ContractError):
        env.service.release(world.org2, world.shop2, mine.lease_id, 1, "holder-a")
    with pytest.raises(ContractError):  # Unknown environment in this product.
        env.service.acquire(
            world.org,
            world.booking,
            env.mission,
            world.env[world.shop],
            "x",
            "h",
            timedelta(minutes=1),
            CLEANUP,
        )


def test_database_enforces_generation_order_one_open_lease_and_final_release(env: Env):
    lease = env.acquire()
    with psycopg.connect(env.world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                "INSERT INTO environment_leases (organization_id, product_id, lease_id, "
                "environment_id, mission_id, generation, state, expires_at, document) "
                "SELECT organization_id, product_id, %s, environment_id, mission_id, 5, "
                "'provisioning', expires_at, document FROM environment_leases",
                (uuid4(),),
            )
    with psycopg.connect(env.world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                "INSERT INTO environment_leases (organization_id, product_id, lease_id, "
                "environment_id, mission_id, generation, state, expires_at, document) "
                "SELECT organization_id, product_id, %s, environment_id, mission_id, 2, "
                "'provisioning', expires_at, document FROM environment_leases",
                (uuid4(),),
            )
    env.service.release(env.world.org, env.world.shop, lease.lease_id, 1, "holder-a")
    with psycopg.connect(env.world.database.runtime_url) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE environment_leases SET state = 'ready'")
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM environment_log")
