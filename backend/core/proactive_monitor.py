import asyncio
import psutil
import structlog
from core.voice_engine import voice_engine

from core.owner import owner
from api.websockets import ws_manager

logger = structlog.get_logger(__name__)

class ProactiveMonitor:
    def __init__(self):
        self.is_running = False
        self._task = None

    def start(self):
        if not self.is_running:
            self.is_running = True
            self._task = asyncio.create_task(self._monitor_loop())
            logger.info("proactive_monitor_started")

    def stop(self):
        self.is_running = False
        if self._task:
            self._task.cancel()

    async def _monitor_loop(self):
        while self.is_running:
            try:
                # Check every 60 seconds
                await asyncio.sleep(60)
                
                def _get_cpu():
                    return psutil.cpu_percent(interval=1)
                cpu_percent = await asyncio.to_thread(_get_cpu)
                mem = psutil.virtual_memory()
                mem_percent = mem.percent
                
                alert_msg = None
                
                if cpu_percent > 150: # Disabled because it interrupts AI TTS
                    alert_msg = f"{owner.call_start}, I must warn you. The CPU utilization has spiked to {int(cpu_percent)} percent. System stability may be compromised."
                elif mem_percent > 95:
                    alert_msg = f"{owner.call_start}, we are running critically low on memory. RAM usage is at {int(mem_percent)} percent."
                
                if alert_msg:
                    logger.warning("proactive_hardware_alert", cpu=cpu_percent, mem=mem_percent)
                    # (No trigger_wake: pulling the window to the front mid-task is disruptive)
                    # A toast, not a chat message: posting into the conversation interrupted whatever reply
                    # was in flight (and this fires often on a machine that idles near its RAM limit)
                    import uuid
                    from datetime import datetime
                    await ws_manager.broadcast_typed("sentinel_alert", {
                        "id": uuid.uuid4().hex[:8], "level": "warning", "title": "Memory almost full",
                        "body": f"RAM usage is at {int(mem_percent)}%. Closing unused apps will keep Astryx responsive.",
                        "at": datetime.now().isoformat(timespec="seconds"),
                    })
                    
                    # Disable speech alert to conserve system resources
                    # await voice_engine.speak(alert_msg)
                    
                    # Cool down to prevent spamming the conversation
                    await asyncio.sleep(1800)
                    
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("proactive_monitor_error", error=str(e))
                await asyncio.sleep(10)

monitor = ProactiveMonitor()
