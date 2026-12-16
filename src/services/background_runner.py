"""Background task runner for periodic expiry cleanup.

This module provides a background task scheduler that runs periodic
cleanup tasks without blocking main operations. It uses asyncio.create_task()
for background execution and handles task exceptions gracefully.
"""

import asyncio
import logging
from typing import Callable, Optional

logger = logging.getLogger(__name__)


class BackgroundRunner:
    """
    Background task scheduler for periodic cleanup operations.

    Manages background tasks that run periodically without blocking
    main application operations. Provides start/stop lifecycle management
    and graceful exception handling for background tasks.
    """

    def __init__(
        self,
        cleanup_interval: float = 60.0,
        cleanup_callback: Optional[Callable[[], None]] = None,
    ):
        """
        Initialize the BackgroundRunner.

        Args:
            cleanup_interval: Time in seconds between cleanup runs (default 60).
            cleanup_callback: Async function to call for cleanup operations.
        """
        self._cleanup_interval = cleanup_interval
        self._cleanup_callback = cleanup_callback
        self._task: Optional[asyncio.Task[None]] = None
        self._running = False
        self._stopped = asyncio.Event()

    async def start(self) -> None:
        """
        Start the background task scheduler.

        Creates and starts the background cleanup task.
        Safe to call multiple times - subsequent calls are no-ops.
        """
        if self._running:
            logger.warning("BackgroundRunner already started")
            return

        if self._cleanup_callback is None:
            raise ValueError("Cleanup callback not set before starting")

        self._running = True
        self._stopped.clear()

        # Create background task
        self._task = asyncio.create_task(
            self._cleanup_loop(), name="background_cleanup"
        )

        logger.info(
            f"BackgroundRunner started with cleanup interval "
            f"of {self._cleanup_interval} seconds"
        )

    async def stop(self) -> None:
        """
        Stop the background task scheduler.

        Cancels the background task and waits for it to complete.
        Safe to call multiple times - subsequent calls are no-ops.
        """
        if not self._running:
            logger.warning("BackgroundRunner not running")
            return

        if self._task is None:
            logger.warning("BackgroundRunner task is None")
            self._running = False
            return

        logger.info("Stopping BackgroundRunner...")

        # Cancel the task
        self._task.cancel()

        try:
            await self._task
        except asyncio.CancelledError:
            logger.info("Background task cancelled successfully")
        except Exception as e:
            logger.error(f"Background task error during cancellation: {e}")
        finally:
            self._task = None
            self._running = False
            self._stopped.set()

        logger.info("BackgroundRunner stopped")

    def set_cleanup_callback(
        self, callback: Callable[[], asyncio.Awaitable[int]]
    ) -> None:
        """
        Set the cleanup callback function.

        Args:
            callback: Async function that performs cleanup and returns
                     the number of items cleaned up.
        """
        self._cleanup_callback = callback
        logger.info("Cleanup callback set")

    async def _cleanup_loop(self) -> None:
        """
        Main background loop that runs cleanup periodically.

        Runs the cleanup callback at the configured interval,
        handles exceptions gracefully, and continues running
        until stopped.
        """
        logger.info("Background cleanup loop started")

        while self._running:
            try:
                # Wait for the cleanup interval
                try:
                    await asyncio.wait_for(
                        self._stopped.wait(), timeout=self._cleanup_interval
                    )
                    # Event was set, we're stopping
                    break
                except asyncio.TimeoutError:
                    # Interval elapsed, run cleanup
                    pass

                # Execute cleanup callback
                if self._cleanup_callback is not None:
                    try:
                        cleaned = await self._cleanup_callback()
                        if cleaned > 0:
                            logger.info(f"Cleanup completed: {cleaned} items processed")
                    except Exception as e:
                        logger.error(f"Cleanup callback failed: {e}", exc_info=True)

            except asyncio.CancelledError:
                logger.info("Background cleanup loop cancelled")
                raise

            except Exception as e:
                logger.error(f"Unexpected error in cleanup loop: {e}", exc_info=True)

        logger.info("Background cleanup loop stopped")

    @property
    def is_running(self) -> bool:
        """Check if the background runner is currently running."""
        return self._running

    async def wait_until_stopped(self) -> None:
        """Wait until the background runner has fully stopped."""
        await self._stopped.wait()
