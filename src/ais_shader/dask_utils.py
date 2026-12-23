"""Shared Dask client/cluster helpers for ais-shader."""

import logging
import os
from typing import Optional

from dask.distributed import Client, LocalCluster

logger = logging.getLogger(__name__)


def create_dask_client(
    scheduler: Optional[str] = None,
    cluster_type: str = "local",
    n_workers: int = 4,
    cores_per_worker: int = 16,
    memory_per_worker: str = "28GB",
    walltime: str = "01:00:00",
    queue: str = "rome",
    interface: str = "ib0",
) -> tuple[Optional[object], Client]:
    """Create a Dask client from a scheduler URL, SLURMCluster, or LocalCluster."""
    if scheduler:
        return None, Client(scheduler)
    if cluster_type == "slurm":
        try:
            from dask_jobqueue import SLURMCluster
        except ImportError as exc:
            raise ImportError(
                "dask-jobqueue is required for cluster_type='slurm'. "
                "Install it with `pip install ais-shader[slurm]` or `uv sync --extra slurm`."
            ) from exc

        os.makedirs("logs/dask_slurm", exist_ok=True)
        logger.info(
            "Launching SLURMCluster (queue=%s, workers=%d, cores=%d, mem=%s, walltime=%s)...",
            queue, n_workers, cores_per_worker, memory_per_worker, walltime,
        )
        cluster = SLURMCluster(
            queue=queue,
            cores=cores_per_worker,
            memory=memory_per_worker,
            walltime=walltime,
            interface=interface,
            log_directory="logs/dask_slurm",
            job_extra_directives=[
                "--output=logs/dask_slurm/dask_worker_%j.out",
                "--error=logs/dask_slurm/dask_worker_%j.err",
            ],
        )
        cluster.scale(jobs=n_workers)
        client = Client(cluster)
        logger.info("Waiting for at least 1 Slurm worker to register...")
        client.wait_for_workers(1, timeout=180)
        logger.info("Connected Slurm workers: %d", len(client.scheduler_info()["workers"]))
        return cluster, client
    if cluster_type == "local":
        cluster = LocalCluster()
        return cluster, Client(cluster)
    raise ValueError(f"Unsupported cluster_type: {cluster_type!r}. Expected 'local' or 'slurm'.")


def get_dask_client(scheduler: Optional[str] = None, local_fallback: bool = True) -> Optional[Client]:
    """
    Connect to a Dask scheduler, or start a local cluster when none is given.

    Every pipeline entry point takes the same optional ``--scheduler`` address
    and resolves it the same way, so the connect/fall-back/log sequence lives
    here rather than being repeated per entry point.

    local_fallback : bool
        When False, returning None instead of starting a local cluster if no
        scheduler address was given -- for pipelines whose Dask use is
        optional and that otherwise run in-process.
    """
    if scheduler:
        logger.info(f"Connecting to Dask scheduler at {scheduler}...")
        client = Client(scheduler)
    elif local_fallback:
        logger.info("Starting Local Dask Client...")
        client = Client()
    else:
        return None
    logger.info(f"Dask dashboard: {client.dashboard_link}")
    return client
