"""Internet Archive 漫画/书籍批量下载器 - 带GUI界面

功能：
1. Tkinter桌面界面，输入collection ID一键下载
2. 调用OpenAI生成中文标题和简介
3. 每本书独立文件夹：书籍文件 + 9张PNG预览图 + 书籍信息.txt
"""

import os
import sys
import json
import zipfile
import threading
import datetime
import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext, messagebox
from pathlib import Path
from typing import Optional, List, Tuple, Callable

# --- 依赖检查 ---
_missing = []
try:
    import internetarchive as ia
except ImportError:
    _missing.append('internetarchive')
try:
    import fitz  # PyMuPDF
except ImportError:
    _missing.append('PyMuPDF')
try:
    import requests
except ImportError:
    _missing.append('requests')
try:
    from openai import OpenAI
except ImportError:
    _missing.append('openai')
try:
    from PIL import Image
except ImportError:
    _missing.append('Pillow')

if _missing:
    print(f"缺少依赖: {', '.join(_missing)}")
    print(f"当前Python: {sys.executable}")
    print(f"请在终端运行: {sys.executable} -m pip install {' '.join(_missing)}")
    sys.exit(1)

try:
    import rarfile
    HAS_RARFILE = True
except ImportError:
    HAS_RARFILE = False

TARGET_IMAGE_COUNT = 9
# 优先下载PDF格式
PDF_FORMATS = ['PDF', 'Image Container PDF', 'Text PDF']
# 备选可转换格式（按转换优先级排序）
CONVERTIBLE_FORMATS = ['CBZ', 'Comic Book ZIP', 'EPUB', 'CBR', 'Comic Book RAR', 'MOBI', 'DJVU']
# 可被PyMuPDF直接转PDF的扩展名
CONVERTIBLE_EXTS = {'.epub', '.mobi', '.cbz', '.xps', '.fb2', '.svg'}
BOOK_EXTS = {'.pdf', '.cbr', '.cbz', '.epub', '.djvu', '.mobi'}
IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp'}
OPENAI_MODEL = 'gpt-5'

# --- Aria2 配置 ---
import shutil
# 强制添加到PATH，确保在GUI应用中能找到brew安装的aria2
os.environ["PATH"] += os.pathsep + "/usr/local/bin" + os.pathsep + "/opt/homebrew/bin"
ARIA2_BIN = shutil.which('aria2c')

if not ARIA2_BIN:
    # 尝试硬编码常见路径
    for p in ['/opt/homebrew/bin/aria2c', '/usr/local/bin/aria2c']:
        if os.path.exists(p):
            ARIA2_BIN = p
            break

if not ARIA2_BIN:
    print("❌ 严重错误: 未找到 aria2c！请先安装: brew install aria2")
    # 这里不退出，但在GUI初始化时会检查
else:
    print(f"✅ Aria2 已就绪: {ARIA2_BIN}")

# 配置文件路径（和脚本同目录）
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')

# --- 配置重试策略 ---
def configure_ia_session():
    """配置internetarchive的重试策略，增加稳定性"""
    try:
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        
        # 配置重试：总共5次，针对500/502/503/504错误，以及连接/读取错误
        retry_strategy = Retry(
            total=5,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["HEAD", "GET", "OPTIONS", "POST"],
            connect=5,
            read=5
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        
        # 获取ia的全局session并挂载adapter
        session = ia.get_session()
        session.mount("https://", adapter)
        session.mount("http://", adapter)
    except Exception as e:
        print(f"配置重试策略失败: {e}")

# 初始化时配置一次
configure_ia_session()


def load_config() -> dict:
    """加载保存的配置"""
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def save_config(data: dict):
    """保存配置到文件"""
    try:
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def safe_folder_name(name: str, max_len: int = 80) -> str:
    """将字符串转为安全的文件夹名，去除非法字符和无意义的数字前缀"""
    import re
    # 去除形如 [17]、[ 8]、(24) 等数字前缀
    name = re.sub(r'^\s*[\[\(]\s*\d+\s*[\]\)]\s*[-_]?\s*', '', name)
    # 去除开头的纯数字和分隔符（如 "17 - "）
    name = re.sub(r'^\d+\s*[-_]\s*', '', name)
    # 替换文件系统非法字符
    name = re.sub(r'[\\/:*?"<>|]', ' ', name)
    # 合并连续空格
    name = re.sub(r'\s+', ' ', name).strip()
    # 去掉首尾的点和空格
    name = name.strip('. ')
    # 截断
    if len(name) > max_len:
        name = name[:max_len].strip()
    return name if name else 'untitled'


# ============================================================
# Section 1: ImageExtractor - 图片提取
# ============================================================

class ImageExtractor:
    """从书籍文件中提取预览图片"""

    @staticmethod
    def extract_from_pdf(pdf_path: str, output_dir: str, count: int = 9) -> List[str]:
        """从PDF提取前count页为PNG"""
        saved = []
        doc = fitz.open(pdf_path)
        pages_to_extract = min(count, len(doc))
        for i in range(pages_to_extract):
            page = doc[i]
            # 2x缩放，约144 DPI
            pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2))
            out_path = os.path.join(output_dir, f"page_{i+1:02d}.png")
            pixmap.save(out_path)
            saved.append(out_path)
        doc.close()
        return saved

    @staticmethod
    def extract_from_cbz(cbz_path: str, output_dir: str, count: int = 9) -> List[str]:
        """从CBZ(zip)中提取前count张图片"""
        saved = []
        with zipfile.ZipFile(cbz_path, 'r') as zf:
            # 筛选图片文件并排序
            image_files = sorted([
                name for name in zf.namelist()
                if Path(name).suffix.lower() in IMAGE_EXTENSIONS
                and not name.startswith('__MACOSX')
            ])
            for i, name in enumerate(image_files[:count]):
                data = zf.read(name)
                out_path = os.path.join(output_dir, f"page_{i+1:02d}.png")
                # 用Pillow转换为PNG
                import io
                img = Image.open(io.BytesIO(data))
                img.save(out_path, 'PNG')
                saved.append(out_path)
        return saved

    @staticmethod
    def extract_from_cbr(cbr_path: str, output_dir: str, count: int = 9) -> List[str]:
        """从CBR(rar)中提取前count张图片"""
        if not HAS_RARFILE:
            return []
        saved = []
        with rarfile.RarFile(cbr_path, 'r') as rf:
            image_files = sorted([
                name for name in rf.namelist()
                if Path(name).suffix.lower() in IMAGE_EXTENSIONS
            ])
            for i, name in enumerate(image_files[:count]):
                data = rf.read(name)
                out_path = os.path.join(output_dir, f"page_{i+1:02d}.png")
                import io
                img = Image.open(io.BytesIO(data))
                img.save(out_path, 'PNG')
                saved.append(out_path)
        return saved

    @staticmethod
    def fetch_ia_thumbnails(identifier: str, output_dir: str, count: int = 9) -> List[str]:
        """从Internet Archive下载缩略图作为兜底"""
        saved = []
        # 尝试获取多页缩略图
        for i in range(1, count + 1):
            url = f"https://archive.org/download/{identifier}/page/n{i - 1}/mode/1up"
            try:
                resp = requests.get(url, timeout=15)
                if resp.status_code == 200 and len(resp.content) > 1000:
                    out_path = os.path.join(output_dir, f"page_{i:02d}.png")
                    import io
                    img = Image.open(io.BytesIO(resp.content))
                    img.save(out_path, 'PNG')
                    saved.append(out_path)
            except Exception:
                pass
        # 如果一张都没拿到，至少拿封面
        if not saved:
            cover_url = f"https://archive.org/services/img/{identifier}"
            try:
                resp = requests.get(cover_url, timeout=15)
                if resp.status_code == 200 and len(resp.content) > 500:
                    out_path = os.path.join(output_dir, "page_01.png")
                    with open(out_path, 'wb') as f:
                        f.write(resp.content)
                    saved.append(out_path)
            except Exception:
                pass
        return saved

    @staticmethod
    def _pad_to_count(saved: List[str], output_dir: str, count: int = 9) -> List[str]:
        """如果图片不足count张，复制已有图片补齐到count张"""
        if len(saved) >= count or not saved:
            return saved[:count]
        import shutil
        while len(saved) < count:
            # 循环复制已有图片
            src = saved[len(saved) % len(saved) - 1] if len(saved) > 1 else saved[0]
            idx = len(saved) + 1
            dst = os.path.join(output_dir, f"page_{idx:02d}.png")
            if not os.path.exists(dst):
                shutil.copy2(src, dst)
            saved.append(dst)
        return saved

    @staticmethod
    def extract_images(book_dir: str, identifier: str, count: int = 9) -> List[str]:
        """从书籍文件夹中提取图片，按优先级尝试，确保输出恰好count张"""
        # 扫描文件夹中的书籍文件（优先PDF）
        pdf_files = []
        cbz_files = []
        cbr_files = []
        for f in os.listdir(book_dir):
            fl = f.lower()
            full_path = os.path.join(book_dir, f)
            if not os.path.isfile(full_path):
                continue
            if fl.endswith('.pdf'):
                pdf_files.append(full_path)
            elif fl.endswith('.cbz'):
                cbz_files.append(full_path)
            elif fl.endswith('.cbr'):
                cbr_files.append(full_path)

        result = []
        # 按优先级尝试提取：PDF优先
        for files, extractor in [
            (pdf_files, ImageExtractor.extract_from_pdf),
            (cbz_files, ImageExtractor.extract_from_cbz),
            (cbr_files, ImageExtractor.extract_from_cbr),
        ]:
            for filepath in files:
                try:
                    result = extractor(filepath, book_dir, count)
                    if result:
                        break
                except Exception:
                    continue
            if result:
                break

        # 本地提取失败，从IA获取缩略图
        if not result:
            try:
                result = ImageExtractor.fetch_ia_thumbnails(identifier, book_dir, count)
            except Exception:
                result = []

        # 确保恰好count张（补齐或截断）
        if result and len(result) < count:
            result = ImageExtractor._pad_to_count(result, book_dir, count)

        return result[:count]


# ============================================================
# Section 2: BookConverter - 格式转换为PDF
# ============================================================

class BookConverter:
    """将各种书籍格式转换为PDF"""

    @staticmethod
    def convert_to_pdf(src_path: str, output_dir: str) -> Optional[str]:
        """将文件转换为PDF，返回PDF路径。已经是PDF则直接返回None。"""
        ext = Path(src_path).suffix.lower()
        if ext == '.pdf':
            return None  # 已经是PDF，无需转换

        base_name = Path(src_path).stem
        pdf_path = os.path.join(output_dir, f"{base_name}.pdf")

        if os.path.exists(pdf_path):
            return pdf_path  # 已转换过

        if ext in CONVERTIBLE_EXTS:
            return BookConverter._convert_via_fitz(src_path, pdf_path)
        elif ext == '.cbr':
            return BookConverter._convert_cbr_to_pdf(src_path, pdf_path)
        elif ext == '.djvu':
            return BookConverter._convert_djvu_to_pdf(src_path, pdf_path)
        return None

    @staticmethod
    def _convert_via_fitz(src_path: str, pdf_path: str) -> Optional[str]:
        """用PyMuPDF打开EPUB/MOBI/CBZ等并导出为PDF"""
        try:
            doc = fitz.open(src_path)
            doc.convert_to_pdf()  # 确认可转换
            pdf_bytes = doc.convert_to_pdf()
            doc.close()
            with open(pdf_path, 'wb') as f:
                f.write(pdf_bytes)
            return pdf_path
        except Exception:
            return None

    @staticmethod
    def _convert_cbr_to_pdf(cbr_path: str, pdf_path: str) -> Optional[str]:
        """解压CBR中的图片合成PDF"""
        if not HAS_RARFILE:
            return None
        try:
            import io
            with rarfile.RarFile(cbr_path, 'r') as rf:
                image_files = sorted([
                    name for name in rf.namelist()
                    if Path(name).suffix.lower() in IMAGE_EXTENSIONS
                ])
                if not image_files:
                    return None

                # 用PyMuPDF创建PDF
                pdf_doc = fitz.open()
                for name in image_files:
                    data = rf.read(name)
                    img = Image.open(io.BytesIO(data))
                    # 转为RGB（避免RGBA等问题）
                    if img.mode != 'RGB':
                        img = img.convert('RGB')
                    img_bytes = io.BytesIO()
                    img.save(img_bytes, 'JPEG', quality=90)
                    img_bytes.seek(0)

                    img_doc = fitz.open(stream=img_bytes.read(), filetype="jpeg")
                    rect = img_doc[0].rect
                    pdf_page = pdf_doc.new_page(width=rect.width, height=rect.height)
                    pdf_page.insert_image(rect, stream=img_doc.tobytes())
                    img_doc.close()

                pdf_doc.save(pdf_path)
                pdf_doc.close()
                return pdf_path
        except Exception:
            return None

    @staticmethod
    def _convert_djvu_to_pdf(djvu_path: str, pdf_path: str) -> Optional[str]:
        """尝试用系统命令ddjvu转换DJVU为PDF"""
        import subprocess
        try:
            result = subprocess.run(
                ['ddjvu', '-format=pdf', djvu_path, pdf_path],
                capture_output=True, timeout=120
            )
            if result.returncode == 0 and os.path.exists(pdf_path):
                return pdf_path
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return None


# ============================================================
# Section 3: AIGenerator - OpenAI内容生成
# ============================================================

class AIGenerator:
    """使用OpenAI生成书籍的中文标题和简介"""

    def __init__(self, api_key: str, base_url: str = ''):
        kwargs = {'api_key': api_key}
        if base_url:
            kwargs['base_url'] = base_url
        self.client = OpenAI(**kwargs)

    def generate_book_info(self, identifier: str, title: str,
                           metadata: Optional[dict] = None) -> Tuple[str, str]:
        """生成中文标题和简介，返回 (标题, 简介)"""
        # 构建上下文信息
        context_parts = [f"原始标题: {title}", f"标识符: {identifier}"]
        if metadata:
            if metadata.get('creator'):
                creator = metadata['creator']
                if isinstance(creator, list):
                    creator = ', '.join(creator)
                context_parts.append(f"作者: {creator}")
            if metadata.get('date'):
                context_parts.append(f"日期: {metadata['date']}")
            if metadata.get('description'):
                desc = metadata['description']
                if isinstance(desc, list):
                    desc = desc[0]
                # 截断过长的描述
                if len(desc) > 500:
                    desc = desc[:500] + '...'
                context_parts.append(f"描述: {desc}")
            if metadata.get('subject'):
                subj = metadata['subject']
                if isinstance(subj, list):
                    subj = ', '.join(subj[:5])
                context_parts.append(f"主题: {subj}")

        context = '\n'.join(context_parts)

        try:
            system_prompt = """你是一位专业的电子书营销文案专家。根据提供的书籍信息，生成吸引人的中文标题和详细的营销风格简介。

我们售卖的是电子资源（PDF高清电子版），自动发货，请在文案中体现这一点。

要求：
1. 标题格式：类型描述+原文名《XXX》+册数+中文翻译名（如果有的话）
   示例："奇幻冒险法语漫画《Le grand mort》10册全集 大死亡"
   示例："日本经典漫画《NARUTO》72卷完结 火影忍者"
   示例："美国超级英雄漫画《Watchmen》守望者"
   注意：标题必须包含原文书名，如果你知道对应的中文译名就加上，不确定就不加，不要瞎编

2. 简介必须包含以下板块，用换行分隔：
   - 一句话吸引语（有感染力的推荐语，吸引眼球）
   - 故事核心魅力（列出2-3个亮点，每个亮点用"亮点名称：描述"格式）
   - 为何值得拥有？（2-3个理由）
   - 适合谁？（目标读者描述，包含年龄建议）
   - 购买须知（必须包含以下内容，每行用✅开头）：
     ✅ 格式：PDF高清电子版（非实体书）
     ✅ 语言：根据实际情况填写
     ✅ 发货：拍下后自动发货！提供百度网盘下载
     ✅ 售后：如有任何疑问，请随时私聊！

以JSON格式返回：{"title": "中文标题", "introduction": "完整简介内容"}
简介中用\\n换行符分段，不要用markdown格式。"""

            response = self.client.chat.completions.create(
                model=OPENAI_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": context}
                ],
                temperature=0.8,
                max_tokens=1500,
            )
            content = response.choices[0].message.content.strip()
            # 尝试解析JSON（可能被包裹在markdown代码块中）
            if '```' in content:
                content = content.split('```')[1]
                if content.startswith('json'):
                    content = content[4:]
                content = content.strip()
            data = json.loads(content)
            return data.get('title', title), data.get('introduction', '暂无简介')
        except Exception:
            return title, '暂无简介'

    @staticmethod
    def save_book_info(output_dir: str, chinese_title: str, introduction: str) -> str:
        """保存书籍信息到txt文件"""
        out_path = os.path.join(output_dir, '书籍信息.txt')
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(f"标题：{chinese_title}\n\n")
            f.write(f"简介：\n{introduction}\n")
        return out_path


# ============================================================
# Section 3: CollectionDownloader - 下载引擎
# ============================================================

class CollectionDownloader:
    """批量下载Internet Archive collection"""

    def __init__(self, collection_id: str, output_dir: str,
                 api_key: str = '', base_url: str = '',
                 log_callback: Optional[Callable] = None,
                 progress_callback: Optional[Callable] = None):
        self.collection_id = collection_id
        self.output_dir = output_dir
        self.api_key = api_key
        self.log = log_callback or (lambda msg: print(msg))
        self.progress = progress_callback or (lambda cur, total: None)
        self.ai = AIGenerator(api_key, base_url) if api_key else None
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        """执行完整的下载流程"""
        try:
            self.log(f"开始搜索 collection: {self.collection_id}")
            # 搜索重试机制
            items = []
            for attempt in range(3):
                try:
                    items = list(ia.search_items(f'collection:{self.collection_id}', fields=['identifier', 'title']))
                    break
                except Exception as e:
                    if attempt < 2:
                        self.log(f"搜索失败 (尝试 {attempt+1}/3): {e}，将在3秒后重试...")
                        import time
                        time.sleep(3)
                    else:
                        raise e
            total = len(items)

            if total == 0:
                self.log("未找到任何项目，请检查Collection ID是否正确")
                self.progress(0, 0)
                return

            self.log(f"找到 {total} 个项目，开始处理...\n")
            os.makedirs(self.output_dir, exist_ok=True)

            for i, item in enumerate(items, 1):
                if self._stop_event.is_set():
                    self.log("\n用户已停止下载")
                    return

                identifier = item['identifier']
                title = item.get('title', identifier)
                seq = f"c{i:03d}"
                folder_name = f"{seq}_{safe_folder_name(title)}"

                self.log(f"[{i}/{total}] {title}")
                self.progress(i, total)

                item_dir = os.path.join(self.output_dir, folder_name)
                os.makedirs(item_dir, exist_ok=True)

                try:
                    self._process_item(identifier, title, item_dir)
                    self.log(f"  ✓ 完成 → {folder_name}\n")
                except Exception as e:
                    self.log(f"  ✗ 处理失败: {e}\n")
                    continue

            self.log(f"\n全部完成！共处理 {total} 个项目")
            self.log(f"输出目录: {self.output_dir}")

        except Exception as e:
            self.log(f"搜索失败: {e}")

    def _get_best_file(self, item) -> Optional[dict]:
        """从item中选择最佳下载文件 (PDF > CBZ > EPUB > ..."""
        # 获取所有文件列表 (item.files是字典列表)
        files = item.files
        
        # 1. 优先寻找PDF
        for fmt in PDF_FORMATS:
            candidates = [f for f in files if f.get('format') == fmt]
            if candidates:
                # 按大小降序，通常最大的最清晰
                candidates.sort(key=lambda x: int(x['size']) if 'size' in x and str(x['size']).isdigit() else 0, reverse=True)
                return candidates[0]
        
        # 2. 其次寻找可转换格式
        # 优先级映射
        fmt_priority = {
            'CBZ': 1, 'Comic Book ZIP': 1,
            'EPUB': 2,
            'CBR': 3, 'Comic Book RAR': 3,
            'MOBI': 4,
            'DJVU': 5
        }
        
        candidates = []
        for f in files:
            fmt = f.get('format')
            p = fmt_priority.get(fmt)
            if p:
                candidates.append((p, f))
        
        if candidates:
            # 按优先级排序
            candidates.sort(key=lambda x: x[0])
            return candidates[0][1]
            
        return None

    def _download_with_aria2(self, url: str, dest_dir: str, filename: str) -> bool:
        """调用aria2c下载文件 (强制模式)"""
        import subprocess
        
        if not ARIA2_BIN:
            self.log("❌ 错误: 未安装 aria2c，无法下载")
            return False
            
        self.log(f"  🚀 Aria2下载中: {filename}")
        
        # 构造命令: 16线程, 伪装User-Agent,超时重试
        cmd = [
            ARIA2_BIN,
            '-x', '16',       # 16个连接
            '-s', '16',       # 16个服务器连接
            '-k', '1M',       # 最小分片
            '--dir', dest_dir,
            '--out', filename,
            '--allow-overwrite=true',
            '--file-allocation=none', # 快速分配
            '--summary-interval=0',   # 减少输出
            '--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            '--max-tries=5',          # 自动重试5次
            '--retry-wait=3',         # 重试间隔
            '--connect-timeout=60',
            '--timeout=60',
            url
        ]
        
        try:
            # 捕获输出以便出错时查看
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if result.returncode == 0 and os.path.exists(os.path.join(dest_dir, filename)):
                return True
            else:
                self.log(f"  ❌ Aria2返回错误码 {result.returncode}")
                if result.stderr:
                    err_msg = str(result.stderr).strip()
                    self.log(f"  错误详情: {err_msg[:200]}")
                return False

        except subprocess.TimeoutExpired:
             self.log("  ❌ Aria2下载超时")
             return False
        except Exception as e:
            self.log(f"  ⚠️ Aria2异常: {e}")
            return False

    def _process_item(self, identifier: str, title: str, item_dir: str):
        """处理单个项目：强制Aria2下载 → 确保PDF → 提取图片 → 生成AI信息 → 清理多余文件"""
        # 0. 检查是否已完成
        if os.path.exists(item_dir):
            has_pdf = any(f.lower().endswith('.pdf') for f in os.listdir(item_dir))
            has_info = '书籍信息.txt' in os.listdir(item_dir)
            has_images = all(f"page_{i:02d}.png" in os.listdir(item_dir) for i in range(1, 10))
            if has_pdf and has_info and has_images:
                self.log(f"  ✓ 已存在完整文件，跳过")
                return

        import shutil
        
        # 1. 强制使用 Aria2 下载
        download_success = False
        
        try:
            self.log(f"  分析文件列表...")
            # 获取item元数据
            item = ia.get_item(identifier)
            best_file = self._get_best_file(item)
            
            if best_file:
                filename = best_file['name']
                file_url = item.get_file(filename).url
                
                # 尝试下载，失败则循环重试几次
                for attempt in range(3):
                    if self._download_with_aria2(file_url, item_dir, filename):
                        download_success = True
                        break
                    else:
                        if attempt < 2:
                            self.log(f"  下载失败，等待5秒后重试 ({attempt+1}/3)...")
                            import time
                            time.sleep(5)
                
                if not download_success:
                    self.log(f"  ❌ Aria2下载失败: {filename}")
                    # 强制模式下，如果不成功则跳过，不回退到慢速下载
                    # 除非是特殊的小文件问题? 不，用户要求强制。
                    shutil.rmtree(item_dir, ignore_errors=True)
                    return # 直接结束该项目处理
            else:
                self.log("  ⚠️ 未找到PDF或漫画文件")
                shutil.rmtree(item_dir, ignore_errors=True)
                return

        except Exception as e:
            self.log(f"  ❌ 处理异常: {e}")
            shutil.rmtree(item_dir, ignore_errors=True)
            return

        # 检查下载结果
        if not download_success: # 双重检查
             return

        # 2. 确保有PDF（转换并清理）

        # 2. 确保有PDF（转换并清理）
        self._ensure_pdf(item_dir, identifier)

        # 3. 提取图片
        self.log(f"  提取预览图片...")
        try:
            images = ImageExtractor.extract_images(item_dir, identifier, TARGET_IMAGE_COUNT)
            self.log(f"  提取了 {len(images)} 张图片")
        except Exception as e:
            self.log(f"  图片提取失败: {e}")

        # 4. AI生成标题和简介
        if self.ai:
            ai_gen = self.ai
            self.log(f"  生成AI简介...")
            try:
                # 如果之前没获取item，这里获取一下
                ia_item = ia.get_item(identifier)
                metadata = ia_item.metadata if ia_item else {}
                chinese_title, introduction = ai_gen.generate_book_info(
                    identifier, title, metadata
                )
                AIGenerator.save_book_info(item_dir, chinese_title, introduction)
                self.log(f"  AI简介已保存")
            except Exception as e:
                AIGenerator.save_book_info(item_dir, title, '暂无简介')
                self.log(f"  AI生成失败({e})，已保存原始标题")
        else:
            AIGenerator.save_book_info(item_dir, title, '暂无简介（未配置OpenAI API Key）')
        
        # 5. 最终清理：只保留 PDF + 书籍信息.txt + 9张图片
        self._cleanup_folder(item_dir)

    def _ensure_pdf(self, item_dir: str, identifier: str):
        """确保文件夹中有且只有一个PDF，转换后删除源文件"""
        # 检查是否已有PDF
        pdf_files = [f for f in os.listdir(item_dir)
                     if f.lower().endswith('.pdf') and os.path.isfile(os.path.join(item_dir, f))]
        if pdf_files:
            # self.log(f"  已有PDF文件: {pdf_files[0]}") # 减少日志刷屏
            return

        # 按优先级排序可转换的文件：CBZ > EPUB > CBR > MOBI > DJVU
        priority = {'.cbz': 1, '.epub': 2, '.cbr': 3, '.mobi': 4, '.djvu': 5}
        convertible = []
        for f in os.listdir(item_dir):
            full_path = os.path.join(item_dir, f)
            if not os.path.isfile(full_path):
                continue
            ext = Path(f).suffix.lower()
            if ext in CONVERTIBLE_EXTS or ext in {'.cbr', '.djvu'}:
                convertible.append((priority.get(ext, 99), full_path))
        
        convertible.sort(key=lambda x: x[0])

        if not convertible:
            self.log(f"  未找到可转换的文件")
            return

        # 转换优先级最高的文件
        src = convertible[0][1]
        self.log(f"  正在将 {Path(src).name} 转换为PDF...")
        try:
            pdf_path = BookConverter.convert_to_pdf(src, item_dir)
            if pdf_path:
                self.log(f"  转换成功: {Path(pdf_path).name}")
            else:
                self.log(f"  转换失败")
        except Exception as e:
            self.log(f"  转换异常: {e}")
    
    def _cleanup_folder(self, item_dir: str):
        """清理文件夹，只保留：1个PDF + 书籍信息.txt + 9张图片"""
        allowed_files = set()
        
        # 找到PDF（只保留一个）
        pdf_files = sorted([f for f in os.listdir(item_dir) if f.lower().endswith('.pdf')])
        if pdf_files:
            allowed_files.add(pdf_files[0])
        
        # 保留书籍信息.txt
        if '书籍信息.txt' in os.listdir(item_dir):
            allowed_files.add('书籍信息.txt')
        
        # 保留9张图片
        for i in range(1, 10):
            img_name = f"page_{i:02d}.png"
            if img_name in os.listdir(item_dir):
                allowed_files.add(img_name)
        
        # 删除其他所有文件
        deleted = []
        for f in os.listdir(item_dir):
            if f not in allowed_files:
                full_path = os.path.join(item_dir, f)
                if os.path.isfile(full_path):
                    os.remove(full_path)
                    deleted.append(f)
        
        if deleted:
            self.log(f"  已清理 {len(deleted)} 个多余文件")


# ============================================================
# Section 5: DownloaderApp - Tkinter GUI
# ============================================================

class DownloaderApp:
    """桌面下载器界面"""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Internet Archive 漫画/书籍下载器")
        self.root.geometry("720x580")
        self.root.resizable(True, True)

        self.downloader: Optional[CollectionDownloader] = None
        self.worker_thread: Optional[threading.Thread] = None

        self._create_widgets()
        self._load_saved_config()

    def _create_widgets(self):
        # 主框架
        main_frame = ttk.Frame(self.root, padding=15)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # --- 输入区域 ---
        input_frame = ttk.LabelFrame(main_frame, text="下载设置", padding=10)
        input_frame.pack(fill=tk.X, pady=(0, 10))

        # Collection ID
        row0 = ttk.Frame(input_frame)
        row0.pack(fill=tk.X, pady=3)
        ttk.Label(row0, text="Collection ID:", width=15, anchor='e').pack(side=tk.LEFT)
        self.collection_entry = ttk.Entry(row0)
        self.collection_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))

        # OpenAI API Key
        row1 = ttk.Frame(input_frame)
        row1.pack(fill=tk.X, pady=3)
        ttk.Label(row1, text="OpenAI API Key:", width=15, anchor='e').pack(side=tk.LEFT)
        self.apikey_entry = ttk.Entry(row1, show='*')
        self.apikey_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))
        ttk.Label(row1, text="(可选)", foreground='gray').pack(side=tk.LEFT, padx=(5, 0))

        # API Base URL（中转地址）
        row1b = ttk.Frame(input_frame)
        row1b.pack(fill=tk.X, pady=3)
        ttk.Label(row1b, text="API Base URL:", width=15, anchor='e').pack(side=tk.LEFT)
        self.baseurl_entry = ttk.Entry(row1b)
        self.baseurl_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 0))
        self.baseurl_entry.insert(0, 'https://api.tu-zi.com/v1')
        ttk.Label(row1b, text="(中转地址)", foreground='gray').pack(side=tk.LEFT, padx=(5, 0))

        # 输出目录
        row2 = ttk.Frame(input_frame)
        row2.pack(fill=tk.X, pady=3)
        ttk.Label(row2, text="输出目录:", width=15, anchor='e').pack(side=tk.LEFT)
        self.output_entry = ttk.Entry(row2)
        self.output_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(5, 5))
        self.output_entry.insert(0, os.path.join(os.path.expanduser('~'), 'Desktop', 'downloads'))
        ttk.Button(row2, text="浏览...", command=self._select_output_dir).pack(side=tk.LEFT)

        # --- 按钮区域 ---
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=(0, 10))

        self.start_btn = ttk.Button(btn_frame, text="开始下载", command=self._start_download)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 10))

        # Aria2 状态指示
        self.aria2_status = ttk.Label(btn_frame, text="检查Aria2...", foreground="gray")
        self.aria2_status.pack(side=tk.LEFT, padx=(10, 10))
        if ARIA2_BIN:
            self.aria2_status.config(text="🚀 Aria2 已启用", foreground="green")
        else:
            self.aria2_status.config(text="❌ 未找到 Aria2", foreground="red")
            messagebox.showwarning("缺少组件", "未检测到 Aria2c，无法进行高速下载。\n请使用 `brew install aria2` 安装。")

        self.stop_btn = ttk.Button(btn_frame, text="停止", command=self._stop_download, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT)

        # --- 进度条 ---
        progress_frame = ttk.Frame(main_frame)
        progress_frame.pack(fill=tk.X, pady=(0, 10))

        self.progress_bar = ttk.Progressbar(progress_frame, mode='determinate')
        self.progress_bar.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

        self.progress_label = ttk.Label(progress_frame, text="就绪", width=12)
        self.progress_label.pack(side=tk.LEFT)

        # --- 日志区域 ---
        log_frame = ttk.LabelFrame(main_frame, text="日志", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True)

        self.log_area = scrolledtext.ScrolledText(log_frame, height=15, state=tk.DISABLED,
                                                   font=('Menlo', 11))
        self.log_area.pack(fill=tk.BOTH, expand=True)

    def _select_output_dir(self):
        dir_path = filedialog.askdirectory(title="选择输出目录")
        if dir_path:
            self.output_entry.delete(0, tk.END)
            self.output_entry.insert(0, dir_path)

    def _load_saved_config(self):
        """启动时加载上次保存的配置"""
        cfg = load_config()
        if cfg.get('api_key'):
            self.apikey_entry.insert(0, cfg['api_key'])
        if cfg.get('base_url'):
            self.baseurl_entry.delete(0, tk.END)
            self.baseurl_entry.insert(0, cfg['base_url'])
        if cfg.get('output_dir'):
            self.output_entry.delete(0, tk.END)
            self.output_entry.insert(0, cfg['output_dir'])

    def _save_current_config(self):
        """保存当前配置到文件"""
        save_config({
            'api_key': self.apikey_entry.get().strip(),
            'base_url': self.baseurl_entry.get().strip(),
            'output_dir': self.output_entry.get().strip(),
        })

    def _log(self, message: str):
        """线程安全的日志输出"""
        timestamp = datetime.datetime.now().strftime('%H:%M:%S')
        text = f"[{timestamp}] {message}\n"

        def _update():
            self.log_area.config(state=tk.NORMAL)
            self.log_area.insert(tk.END, text)
            self.log_area.see(tk.END)
            self.log_area.config(state=tk.DISABLED)

        self.root.after(0, _update)

    def _update_progress(self, current: int, total: int):
        """线程安全的进度更新"""
        def _update():
            if total > 0:
                self.progress_bar['maximum'] = total
                self.progress_bar['value'] = current
                self.progress_label.config(text=f"{current}/{total}")
            else:
                self.progress_bar['value'] = 0
                self.progress_label.config(text="0/0")
        self.root.after(0, _update)

    def _start_download(self):
        collection_id = self.collection_entry.get().strip()
        output_dir = self.output_entry.get().strip()
        api_key = self.apikey_entry.get().strip()
        base_url = self.baseurl_entry.get().strip()

        if not collection_id:
            messagebox.showwarning("提示", "请输入Collection ID")
            return
        if not output_dir:
            messagebox.showwarning("提示", "请选择输出目录")
            return

        # 保存配置（API Key、Base URL、输出目录）
        self._save_current_config()

        # 更新UI状态
        self.start_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self.progress_bar['value'] = 0
        self.progress_label.config(text="搜索中...")

        # 清空日志
        self.log_area.config(state=tk.NORMAL)
        self.log_area.delete('1.0', tk.END)
        self.log_area.config(state=tk.DISABLED)

        # 创建下载器并启动工作线程
        self.downloader = CollectionDownloader(
            collection_id=collection_id,
            output_dir=output_dir,
            api_key=api_key,
            base_url=base_url,
            log_callback=self._log,
            progress_callback=self._update_progress,
        )

        def worker():
            self.downloader.run()
            self.root.after(0, self._on_download_complete)

        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()

    def _stop_download(self):
        if self.downloader:
            self.downloader.stop()
        self.stop_btn.config(state=tk.DISABLED)

    def _on_download_complete(self):
        self.start_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        self.progress_label.config(text="完成")
        messagebox.showinfo("完成", "下载任务已结束！")


# ============================================================
# Section 5: 入口
# ============================================================

def main():
    root = tk.Tk()
    DownloaderApp(root)
    root.mainloop()


if __name__ == '__main__':
    main()
