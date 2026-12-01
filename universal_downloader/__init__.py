"""万能下载器公共 Python 接口。"""

from universal_downloader.core.downloader import XhsDownloader, extract_urls_from_text
from universal_downloader.core.v2_downloader import XhsV2Downloader, LocalCliEngine, EngineNotReady
from universal_downloader.core.models import NoteResult, DownloadResult

__version__ = "5.0.0"
__all__ = ["XhsDownloader", "XhsV2Downloader", "LocalCliEngine", "EngineNotReady",
           "extract_urls_from_text", "NoteResult", "DownloadResult"]
