import os
import re
import json
import time
import shutil
import subprocess
import argparse
import urllib.request
import urllib.error
import urllib.parse
import urllib.error
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional, Set

# Rutas base del proyecto
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COURSES_DIR = os.path.join(BASE_DIR, "public", "data", "courses")

def load_dotenv_file():
    """Carga variables desde el archivo .env en el directorio raíz del proyecto."""
    env_path = os.path.join(BASE_DIR, ".env")
    if os.path.isfile(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip("'\"")
                    if key not in os.environ:
                        os.environ[key] = val

load_dotenv_file()

GOOGLE_DRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "")
GOOGLE_DRIVE_API_KEY = os.getenv("GOOGLE_DRIVE_API_KEY", "")

SUPABASE_URL = os.getenv("SUPABASE_URL") or os.getenv("VITE_SUPABASE_URL", "")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_ANON_KEY") or os.getenv("VITE_SUPABASE_ANON_KEY", "")
SUPABASE_USER_EMAIL = os.getenv("SUPABASE_USER_EMAIL") or os.getenv("VITE_SUPABASE_USER_EMAIL") or os.getenv("SUPABASE_EMAIL") or os.getenv("VITE_SUPABASE_EMAIL", "")
SUPABASE_USER_PASSWORD = os.getenv("SUPABASE_USER_PASSWORD") or os.getenv("VITE_SUPABASE_USER_PASSWORD") or os.getenv("SUPABASE_PASSWORD") or os.getenv("VITE_SUPABASE_PASSWORD", "")

def standardize_name(name: str) -> str:
    """Reemplaza espacios y separadores por guiones bajos, preservando caracteres legibles."""
    if not name:
        return ""
    cleaned = re.sub(r'\s+', '_', name.strip())
    cleaned = re.sub(r'_+', '_', cleaned)
    return cleaned

IGNORED_SYSTEM_FILES = {"desktop.ini", "thumbs.db", ".ds_store"}

SPECIAL_FOLDER_CODES = {
    "fc_general": "FC_GENERAL",
    "fc_planes_de_estudio": "FC_PLANES",
}

def parse_course_folder_name(folder_name: str, fallback_counter: int) -> tuple[str, str]:
    """
    Analiza el nombre de la carpeta principal del curso.
    Formato esperado: "[Nombre del curso] - [Código del curso]"
    Retorna (course_id, course_name_standardized)
    """
    normalized_key = folder_name.strip().lower()
    if normalized_key in SPECIAL_FOLDER_CODES:
        return SPECIAL_FOLDER_CODES[normalized_key], standardize_name(folder_name)

    parts = folder_name.split(" - ")
    if len(parts) >= 2:
        code_part = parts[-1].strip()
        name_part = " - ".join(parts[:-1]).strip()
        clean_code = re.sub(r'[^A-Za-z0-9_-]', '', code_part)
        if clean_code:
            return clean_code, standardize_name(name_part)
    
    fallback_id = f"AA{fallback_counter:03d}"
    return fallback_id, standardize_name(folder_name)

def annotate_node_total_files(node: Dict[str, Any]) -> int:
    """
    Anota recursivamente cada nodo carpeta con total_files y retorna la cantidad de archivos.
    (Unificación del proceso annotate_courses_json.py)
    """
    if not isinstance(node, dict):
        return 0
    
    if node.get("type") == "file":
        return 1
    
    children = node.get("children", [])
    total = 0
    if isinstance(children, list):
        for child in children:
            total += annotate_node_total_files(child)
            
    if node.get("type") == "folder":
        node["total_files"] = total
        
    return total

def collect_file_nodes(node: Dict[str, Any], current_path: str = "") -> List[Dict[str, Any]]:
    """Extrae la lista plana de todos los archivos del árbol para sincronizar con Supabase."""
    files = []
    if not isinstance(node, dict):
        return files

    node_type = node.get("type")
    node_name = node.get("name", "")

    if node_type == "file":
        # Extraer categoría a partir del primer nivel del árbol de directorios
        category = "General"
        if current_path:
            parts = current_path.split("/")
            category = parts[0] if parts else "General"

        files.append({
            "name": node_name,
            "drive_file_id": node.get("id", ""),
            "file_path": f"{current_path}/{node_name}" if current_path else node_name,
            "folder_category": category,
            "mime_type": node.get("mimeType", "application/pdf"),
            "size_bytes": node.get("size") or 0
        })
    elif node_type == "folder":
        new_path = f"{current_path}/{node_name}" if current_path else node_name
        for child in node.get("children", []):
            files.extend(collect_file_nodes(child, new_path))

    return files

class SupabaseUploader:
    """Cliente HTTP para sincronizar la misma información de cursos con Supabase REST API."""
    def __init__(self, url: str, key: str, email: str = "", password: str = ""):
        self.url = url.rstrip('/')
        self.key = key
        self.email = email
        self.password = password
        self.access_token = None

    def is_configured(self) -> bool:
        return bool(self.url and self.key and self.url.startswith("http"))

    def authenticate(self) -> bool:
        if not self.email or not self.password or not self.is_configured():
            return False
        
        auth_url = f"{self.url}/auth/v1/token?grant_type=password"
        headers = {
            "apikey": self.key,
            "Content-Type": "application/json"
        }
        body = json.dumps({"email": self.email, "password": self.password}).encode('utf-8')
        req = urllib.request.Request(auth_url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req) as resp:
                res_data = json.loads(resp.read().decode('utf-8'))
                if "access_token" in res_data:
                    self.access_token = res_data["access_token"]
                    print(f"[SupabaseUploader] Autenticado exitosamente como usuario ({self.email}).")
                    return True
        except Exception as e:
            print(f"[SupabaseUploader] Error autenticando usuario en Supabase: {e}")
        return False

    def _request(self, endpoint: str, method: str = "GET", data: Any = None, prefer_headers: str = "return=representation") -> Any:
        if not self.is_configured():
            return None

        if not self.access_token and self.email and self.password:
            self.authenticate()

        bearer_token = self.access_token if self.access_token else self.key

        full_url = f"{self.url}/rest/v1/{endpoint}"
        headers = {
            "apikey": self.key,
            "Authorization": f"Bearer {bearer_token}",
            "Content-Type": "application/json",
            "Prefer": prefer_headers
        }

        req_body = json.dumps(data).encode('utf-8') if data is not None else None
        req = urllib.request.Request(full_url, data=req_body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req) as response:
                res_bytes = response.read()
                if res_bytes:
                    return json.loads(res_bytes.decode('utf-8'))
                return []
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode('utf-8')[:300]
            except Exception:
                pass
            print(f"[SupabaseUploader] Error HTTP {e.code} {method} {endpoint.split('?')[0]}: {detail}")
            return None
        except Exception as e:
            print(f"[SupabaseUploader] Aviso HTTP {method} {endpoint}: {e}")
            return None

    def ensure_faculty(self, code: str = "sistemas", name: str = "Facultad de Ingeniería Industrial y de Sistemas") -> str:
        res = self._request(f"faculties?code=eq.{code}")
        if res and len(res) > 0:
            return res[0]["id"]
        
        new_fac = self._request("faculties", method="POST", data={"code": code, "name": name})
        if new_fac and len(new_fac) > 0:
            return new_fac[0]["id"]
        return ""

    def upsert_course(self, faculty_id: str, course_code: str, full_name: str) -> str:
        clean_code_query = urllib.parse.quote(course_code)
        res = self._request(f"courses?course_code=eq.{clean_code_query}")
        if res and len(res) > 0:
            course_id = res[0]["id"]
            self._request(f"courses?id=eq.{course_id}", method="PATCH", data={"full_name": full_name})
            return course_id

        data = {
            "faculty_id": faculty_id if faculty_id else "a0000000-0000-0000-0000-000000000000",
            "course_code": course_code,
            "full_name": full_name
        }
        new_course = self._request("courses", method="POST", data=data)
        if new_course and len(new_course) > 0:
            return new_course[0]["id"]
        return ""

    def fetch_existing_drive_ids(self, course_db_id: str, page_size: int = 1000) -> Any:
        """
        Obtiene el conjunto de drive_file_id ya registrados para el curso.
        Pagina con limit/offset porque PostgREST limita las filas por respuesta (1000 por defecto en Supabase).
        Retorna None si la consulta falla, para no asumir que el curso está vacío.
        """
        existing = set()
        offset = 0
        while True:
            rows = self._request(
                f"course_materials?select=drive_file_id&course_id=eq.{course_db_id}"
                f"&order=id.asc&limit={page_size}&offset={offset}"
            )
            if rows is None:
                return None
            existing.update(r["drive_file_id"] for r in rows if r.get("drive_file_id"))
            if len(rows) < page_size:
                return existing
            offset += page_size

    def sync_course_materials(self, course_db_id: str, materials: List[Dict[str, Any]]) -> Dict[str, int]:
        """
        Sincronización incremental de 'course_materials' usando el ID de Google Drive como llave:
        consulta los materiales ya registrados del curso e inserta solo los nuevos.
        No elimina ni reescribe registros existentes.
        Retorna {"total", "existing", "new", "inserted", "failed"}; failed=1 indica error de consulta/inserción.
        """
        stats = {"total": len(materials), "existing": 0, "new": 0, "inserted": 0, "failed": 0}
        if not course_db_id:
            stats["failed"] = 1
            return stats
        if not materials:
            return stats

        # 1. Consultar qué materiales ya están en Supabase (por drive_file_id)
        existing_ids = self.fetch_existing_drive_ids(course_db_id)
        if existing_ids is None:
            # Si no se pudo consultar, no insertamos para evitar duplicados
            stats["failed"] = 1
            return stats

        # 2. Filtrar solo los nuevos (también deduplica IDs repetidos dentro del mismo escaneo)
        payload = []
        seen = set(existing_ids)
        for m in materials:
            drive_id = m.get("drive_file_id", "")
            if not drive_id:
                continue
            if drive_id in seen:
                if drive_id in existing_ids:
                    stats["existing"] += 1
                continue
            seen.add(drive_id)
            payload.append({
                "course_id": course_db_id,
                "name": m.get("name", ""),
                "file_path": m.get("file_path", ""),
                "drive_file_id": drive_id,
                "folder_category": m.get("folder_category", "General"),
                "mime_type": m.get("mime_type", "application/pdf"),
                "size_bytes": m.get("size_bytes", 0)
            })
        stats["new"] = len(payload)

        # 3. Insertar únicamente los materiales nuevos en lotes
        batch_size = 100
        for i in range(0, len(payload), batch_size):
            batch = payload[i:i + batch_size]
            res = self._request("course_materials", method="POST", data=batch, prefer_headers="return=minimal")
            if res is not None:
                stats["inserted"] += len(batch)
            else:
                stats["failed"] = 1
        return stats

class UnifiedCourseScanner:
    """
    Proceso unificado de escaneo, anotación, persistencia local (opcional/debug)
    y sincronización a Supabase en base de datos relacional.
    """
    def __init__(
        self,
        storage_dir: str = COURSES_DIR,
        faculty: str = "sistemas",
        folder_id: str = GOOGLE_DRIVE_FOLDER_ID,
        skip_supabase: bool = False,
        dry_run: bool = False,
        use_gdrive_cli: bool = False,
        course_filter: Optional[List[str]] = None,
        prefix_filter: Optional[List[str]] = None,
        skip_existing: bool = False,
        save_local: bool = True,
    ):
        self.storage_dir = storage_dir
        self.faculty = faculty
        self.folder_id = folder_id
        self.skip_supabase = skip_supabase
        self.dry_run = dry_run
        self.use_gdrive_cli = use_gdrive_cli or (not GOOGLE_DRIVE_API_KEY and bool(shutil.which("gdrive")))
        self.course_filter = [c.strip().lower() for c in (course_filter or []) if c.strip()]
        self.prefix_filter = [p.strip().upper() for p in (prefix_filter or []) if p.strip()]
        self.skip_existing = skip_existing
        self.save_local = save_local
        self.failed_folders: List[Dict[str, str]] = []
        if self.save_local and not self.dry_run:
            os.makedirs(self.storage_dir, exist_ok=True)
        self.uploader = SupabaseUploader(SUPABASE_URL, SUPABASE_KEY, SUPABASE_USER_EMAIL, SUPABASE_USER_PASSWORD)

    def run(self) -> List[Dict[str, Any]]:
        print("==================================================")
        print(f"SACU - Proceso Unificado de Cursos ({self.faculty})")
        if self.dry_run:
            print("MODO DRY-RUN: no se escribirán archivos ni se tocará Supabase.")
        print("==================================================")

        # 1. Obtener cursos desde Google Drive o estructura local
        if self.folder_id:
            print(f"[1/3 Escaneo] Conectando a Google Drive Folder ID: {self.folder_id}")
            results = self._scan_google_drive()
        else:
            print("[1/3 Escaneo] GOOGLE_DRIVE_FOLDER_ID no configurado. Procesando archivos locales...")
            results = self._process_local_courses()

        # 2. Guardar archivos localmente (si está habilitado y no es dry-run)
        if self.dry_run:
            total_files = sum(c.get("tree", {}).get("total_files", 0) for c in results)
            print(f"\n[2/3 Almacenamiento Local] [DRY-RUN] Omitido. Cursos detectados: {len(results)}, archivos totales: {total_files}.")
        elif self.save_local:
            print(f"\n[2/3 Almacenamiento Local] Guardando JSONs anotados en '{self.storage_dir}'...")
            self._save_local_files_and_manifest(results)
        else:
            print("\n[2/3 Almacenamiento Local] Omitido (Modo puramente relacional en base de datos).")

        # 3. Subir información relacional a Supabase para SACU y otros aplicativos
        if self.dry_run or self.skip_supabase:
            print("\n[3/3 Sincronización Relacional Supabase] Omitida (--skip-supabase / --dry-run).")
        else:
            print("\n[3/3 Sincronización Relacional Supabase] Guardando cursos y materiales en base de datos...")
            self._sync_all_to_supabase(results)

        print("\n==================================================")
        print(f"¡Éxito! Se procesaron {len(results)} cursos.")
        if self.failed_folders:
            print(f"Carpetas con error/omitidas ({len(self.failed_folders)}):")
            for ff in self.failed_folders:
                print(f"  - {ff['id']}: {ff['error']}")
        print("==================================================")
        return results

    def _fetch_drive_items_cli(self, parent_id: str) -> List[Dict[str, Any]]:
        cmd = ["gdrive", "readonly", "ls", parent_id, "--max", "0", "--json"]
        for attempt in range(5):
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
            if proc.returncode == 0:
                stdout = proc.stdout.strip()
                if not stdout:
                    return []
                try:
                    data = json.loads(stdout)
                    return data if isinstance(data, list) else []
                except json.JSONDecodeError as e:
                    print(f"[DriveScanner] Error parseando JSON de gdrive en {parent_id}: {e}")
                    return []
            err_text = (proc.stderr or proc.stdout or "").strip()
            if ("RATE_LIMIT_EXCEEDED" in err_text or "rateLimitExceeded" in err_text or "429" in err_text) and attempt < 4:
                wait_s = 2 ** (attempt + 1)
                print(f"[DriveScanner] Rate limit en gdrive ({parent_id}), reintentando en {wait_s}s...")
                time.sleep(wait_s)
                continue
            print(f"[DriveScanner] Error gdrive CLI en carpeta {parent_id}: {err_text}")
            self.failed_folders.append({"id": parent_id, "error": err_text[:200]})
            return []
        return []

    def _fetch_drive_items(self, parent_id: str) -> List[Dict[str, Any]]:
        if self.use_gdrive_cli:
            return self._fetch_drive_items_cli(parent_id)

        query = f"'{parent_id}' in parents and trashed = false"
        fields = "nextPageToken, files(id, name, mimeType, size, shortcutDetails(targetId,targetMimeType))"
        all_files: List[Dict[str, Any]] = []
        page_token: Optional[str] = None

        while True:
            params = {
                "q": query,
                "fields": fields,
                "pageSize": 1000,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            if GOOGLE_DRIVE_API_KEY:
                params["key"] = GOOGLE_DRIVE_API_KEY

            url = f"https://www.googleapis.com/drive/v3/files?{urllib.parse.urlencode(params)}"

            data = None
            for attempt in range(4):
                req = urllib.request.Request(url)
                try:
                    with urllib.request.urlopen(req) as response:
                        data = json.loads(response.read().decode('utf-8'))
                    break
                except urllib.error.HTTPError as e:
                    if e.code in (403, 429) and attempt < 3:
                        wait_s = 2 ** attempt
                        print(f"[DriveScanner] Rate limit ({e.code}) en {parent_id}, reintentando en {wait_s}s...")
                        time.sleep(wait_s)
                        continue
                    print(f"[DriveScanner] Error HTTP {e.code} en carpeta {parent_id}: {e}")
                    return all_files
                except Exception as e:
                    print(f"[DriveScanner] Error en carpeta {parent_id}: {e}")
                    return all_files

            if not data:
                break

            all_files.extend(data.get("files", []))
            page_token = data.get("nextPageToken")
            if not page_token:
                break

        return all_files

    def _resolve_item_target(self, item: Dict[str, Any]) -> tuple[str, str]:
        mime_type = item.get("mimeType", "application/octet-stream")
        item_id = item.get("id", "")
        if mime_type == "application/vnd.google-apps.shortcut":
            shortcut_details = item.get("shortcutDetails") or {}
            target_id = shortcut_details.get("targetId")
            target_mime = shortcut_details.get("targetMimeType")
            if target_id and target_mime:
                return target_id, target_mime
        return item_id, mime_type

    def _build_tree_recursive(self, item: Dict[str, Any], visited_ids: Optional[Set[str]] = None) -> Optional[Dict[str, Any]]:
        if visited_ids is None:
            visited_ids = set()

        raw_name = item.get('name', '')
        if raw_name.strip().lower() in IGNORED_SYSTEM_FILES:
            return None

        resolved_id, resolved_mime = self._resolve_item_target(item)
        if not resolved_id:
            return None

        is_folder = resolved_mime == 'application/vnd.google-apps.folder'
        std_name = standardize_name(raw_name)

        if is_folder:
            if resolved_id in visited_ids:
                print(f"[DriveScanner] Ciclo detectado en carpeta {std_name} ({resolved_id}), omitiendo.")
                return None
            next_visited = visited_ids | {resolved_id}
            children_items = self._fetch_drive_items(resolved_id)
            children_nodes: List[Dict[str, Any]] = []
            for child in children_items:
                child_node = self._build_tree_recursive(child, next_visited)
                if child_node is not None:
                    children_nodes.append(child_node)
            return {
                "name": std_name,
                "type": "folder",
                "id": resolved_id,
                "children": children_nodes
            }
        else:
            if item.get('mimeType') == 'application/vnd.google-apps.shortcut' and resolved_mime == 'application/vnd.google-apps.shortcut':
                return None
            return {
                "name": std_name,
                "type": "file",
                "id": resolved_id,
                "mimeType": resolved_mime,
                "size": item.get('size')
            }

    def _scan_google_drive(self) -> List[Dict[str, Any]]:
        top_items = self._fetch_drive_items(self.folder_id)
        course_folders = []
        for item in top_items:
            resolved_id, resolved_mime = self._resolve_item_target(item)
            if resolved_mime == 'application/vnd.google-apps.folder' and resolved_id:
                course_folders.append((item, resolved_id))

        results = []
        fallback_counter = 1
        print(f"  ✓ Carpetas/atajos raíz detectados: {len(course_folders)}")

        for folder, resolved_folder_id in course_folders:
            raw_name = folder.get('name', '')
            course_id, course_name = parse_course_folder_name(raw_name, fallback_counter)
            if course_id.startswith("AA"):
                fallback_counter += 1

            if self.course_filter:
                if not any(f in course_id.lower() or f in raw_name.lower() for f in self.course_filter):
                    continue

            if self.prefix_filter:
                cid_upper = course_id.upper()
                if "OTHER" in self.prefix_filter:
                    known_prefixes = ("CM", "CQ", "CC", "CF", "IF")
                    matches_other = not cid_upper.startswith(known_prefixes)
                    other_prefixes = [p for p in self.prefix_filter if p != "OTHER"]
                    matches_explicit = any(cid_upper.startswith(p) for p in other_prefixes)
                    if not (matches_other or matches_explicit):
                        continue
                else:
                    if not any(cid_upper.startswith(p) for p in self.prefix_filter):
                        continue

            if self.skip_existing:
                existing_path = os.path.join(self.storage_dir, f"{course_id}.json")
                if os.path.isfile(existing_path):
                    print(f"  ↷ Omitido (ya existe): {course_id} ({course_name})")
                    continue

            visited_ids = {self.folder_id, resolved_folder_id}
            children_items = self._fetch_drive_items(resolved_folder_id)
            children_nodes: List[Dict[str, Any]] = []
            for child in children_items:
                child_node = self._build_tree_recursive(child, visited_ids)
                if child_node is not None:
                    children_nodes.append(child_node)

            tree = {
                "name": course_name,
                "type": "folder",
                "id": resolved_folder_id,
                "children": children_nodes
            }

            # Anotación unificada de total_files en cada carpeta
            annotate_node_total_files(tree)

            course_data = {
                "course_id": course_id,
                "course_name": course_name,
                "id": resolved_folder_id,
                "scanned_at": datetime.now(timezone.utc).isoformat(),
                "tree": tree
            }
            results.append(course_data)
            print(f"  ✓ Escaneado: {course_id} ({course_name}) - {tree.get('total_files', 0)} archivos")
            if not self.dry_run:
                self._save_single_course_and_rebuild_manifest(course_data)

        return results

    def _process_local_courses(self) -> List[Dict[str, Any]]:
        results = []
        if os.path.exists(self.storage_dir):
            for filename in sorted(os.listdir(self.storage_dir)):
                if filename.endswith(".json") and filename != "index.json":
                    filepath = os.path.join(self.storage_dir, filename)
                    try:
                        with open(filepath, "r", encoding="utf-8") as f:
                            data = json.load(f)
                            if "course_id" in data and "tree" in data:
                                annotate_node_total_files(data["tree"])
                                results.append(data)
                    except Exception as e:
                        print(f"  Error procesando {filename}: {e}")

        if results:
            print(f"  ✓ Se cargaron y anotaron {len(results)} cursos locales existentes.")
            return results

        # Generar mock de muestra si el directorio está completamente vacío
        sample_courses = [
            ("Álgebra Lineal - BMA01", [
                ("Examenes_Parciales", [
                    {"name": "EP_2024_1_Solucionario.pdf", "id": "1DriveFileId_BMA01_EP1"},
                    {"name": "EP_2023_2_Enunciado.pdf", "id": "1DriveFileId_BMA01_EP2"}
                ])
            ]),
            ("Algorítmica y Estructura de Datos - CC201", [
                ("Examenes_Parciales", [
                    {"name": "EP_2024_2_Algoritmos.pdf", "id": "1DriveFileId_CC201_EP1"}
                ])
            ])
        ]
        fallback_counter = 1
        for raw_name, subfolders in sample_courses:
            course_id, course_name = parse_course_folder_name(raw_name, fallback_counter)
            if course_id.startswith("AA"):
                fallback_counter += 1
            folder_children = []
            for sub_name, files in subfolders:
                std_sub_name = standardize_name(sub_name)
                file_nodes = [{
                    "name": standardize_name(f["name"]),
                    "type": "file",
                    "id": f["id"],
                    "mimeType": "application/pdf",
                    "size": 1024 * 500
                } for f in files]
                folder_children.append({
                    "name": std_sub_name,
                    "type": "folder",
                    "id": f"folder_{std_sub_name}",
                    "children": file_nodes
                })

            tree = {
                "name": course_name,
                "type": "folder",
                "id": f"root_{course_id}",
                "children": folder_children
            }
            annotate_node_total_files(tree)
            results.append({
                "course_id": course_id,
                "course_name": course_name,
                "id": f"root_{course_id}",
                "scanned_at": datetime.now(timezone.utc).isoformat(),
                "tree": tree
            })
        return results

    def _save_single_course_and_rebuild_manifest(self, course_data: Dict[str, Any]):
        course_id = course_data.get("course_id", "")
        tree = course_data.get("tree", {})
        annotate_node_total_files(tree)
        output_path = os.path.join(self.storage_dir, f"{course_id}.json")
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(course_data, f, ensure_ascii=False, indent=2)
        self._rebuild_manifest_from_dir()

    def _rebuild_manifest_from_dir(self):
        courses_list = []
        total_scanned_files = 0
        if os.path.exists(self.storage_dir):
            for filename in sorted(os.listdir(self.storage_dir)):
                if filename.endswith(".json") and filename != "index.json":
                    filepath = os.path.join(self.storage_dir, filename)
                    try:
                        with open(filepath, "r", encoding="utf-8") as f:
                            c = json.load(f)
                        tree = c.get("tree", {})
                        total_files = tree.get("total_files")
                        if not isinstance(total_files, int):
                            total_files = annotate_node_total_files(tree)
                        total_scanned_files += total_files
                        courses_list.append({
                            "course_id": c.get("course_id", ""),
                            "course_name": c.get("course_name", ""),
                            "id": c.get("id"),
                            "scanned_at": c.get("scanned_at", datetime.now(timezone.utc).isoformat()),
                            "total_files": total_files
                        })
                    except Exception as e:
                        print(f"  Aviso leyendo {filename} para index.json: {e}")

        courses_list.sort(key=lambda x: x["course_id"])
        manifest = {
            "total_courses": len(courses_list),
            "total_files": total_scanned_files,
            "scanned_at": datetime.now(timezone.utc).isoformat(),
            "courses": courses_list
        }
        manifest_path = os.path.join(self.storage_dir, "index.json")
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)

    def _save_local_files_and_manifest(self, courses_data: List[Dict[str, Any]]):
        for c in courses_data:
            course_id = c.get("course_id", "")
            tree = c.get("tree", {})
            annotate_node_total_files(tree)
            output_path = os.path.join(self.storage_dir, f"{course_id}.json")
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(c, f, ensure_ascii=False, indent=2)

        self._rebuild_manifest_from_dir()
        manifest_path = os.path.join(self.storage_dir, "index.json")
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        print(f"  ✓ Archivos locales guardados: {manifest['total_courses']} cursos totales en manifest 'index.json' ({manifest['total_files']} archivos totales).")

    def _sync_all_to_supabase(self, courses_data: List[Dict[str, Any]]):
        if not self.uploader.is_configured():
            print("  [Supabase] Credenciales no configuradas. Se omitió la sincronización remota.")
            return

        faculty_db_id = self.uploader.ensure_faculty("sistemas", "Facultad de Ingeniería Industrial y de Sistemas")

        failed_courses = []
        for c in courses_data:
            course_id = c.get("course_id", "")
            course_name = c.get("course_name", "")
            tree = c.get("tree", {})

            # 1. Upsert en tabla relacional 'courses'
            course_db_id = self.uploader.upsert_course(faculty_db_id, course_id, course_name)

            # 2. Sincronización incremental en 'course_materials' (solo materiales nuevos por drive_file_id)
            flat_materials = collect_file_nodes(tree)
            stats = self.uploader.sync_course_materials(course_db_id, flat_materials)

            if stats["failed"]:
                failed_courses.append(course_id)
                print(f"  ✗ Error en Supabase: {course_id} ({course_name}) -> "
                      f"{stats['inserted']}/{stats['new']} nuevos insertados ({stats['existing']} ya existían)")
            elif stats["new"] == 0:
                print(f"  = Sin cambios: {course_id} ({course_name}) -> {stats['existing']} materiales ya registrados")
            else:
                print(f"  ✓ Sincronizado en Supabase: {course_id} ({course_name}) -> "
                      f"+{stats['inserted']} nuevos ({stats['existing']} ya existían)")

        if failed_courses:
            raise RuntimeError(f"{len(failed_courses)} curso(s) no se sincronizaron completamente: {', '.join(failed_courses)}")

def main():
    parser = argparse.ArgumentParser(description="Escanea cursos de Google Drive y genera JSONs locales / sincroniza Supabase para SACU.")
    parser.add_argument("--faculty", default="sistemas", help="Código de facultad (ej. sistemas, ciencias)")
    parser.add_argument("--folder-id", default=GOOGLE_DRIVE_FOLDER_ID, help="ID de la carpeta raíz en Google Drive")
    parser.add_argument("--out-dir", default="", help="Directorio de salida para los JSONs")
    parser.add_argument("--skip-supabase", action="store_true", help="Omitir sincronización con Supabase")
    parser.add_argument("--dry-run", action="store_true", help="Escanear sin escribir archivos ni tocar Supabase")
    parser.add_argument("--use-gdrive-cli", action="store_true", help="Usar gdrive CLI en lugar de API Key HTTP directa")
    parser.add_argument("--course-filter", default="", help="Lista separada por comas para filtrar cursos (ej. IF471,BFI01)")
    parser.add_argument("--prefix-filter", default="", help="Prefijos de course_id separados por comas (ej. CM,CQ o OTHER)")
    parser.add_argument("--skip-existing", action="store_true", help="Omitir cursos cuyo JSON ya existe en el directorio de salida")
    parser.add_argument("--debug-local", action="store_true", help="Habilita almacenamiento local (compatibilidad)")
    parser.add_argument("--save-local", action="store_true", help="Habilita almacenamiento local (compatibilidad)")
    parser.add_argument("--no-save-local", action="store_true", help="Omitir almacenamiento local (modo puramente relacional)")
    args = parser.parse_args()

    out_dir = args.out_dir
    if not out_dir:
        if args.faculty == "sistemas":
            out_dir = COURSES_DIR
        else:
            out_dir = os.path.join(BASE_DIR, "public", "data", args.faculty)

    if args.no_save_local:
        save_local = False
    elif args.debug_local or args.save_local or args.out_dir or args.faculty != "sistemas":
        save_local = True
    else:
        save_local = os.getenv("SAVE_LOCAL", "").lower() in ("true", "1", "yes", "")

    course_filter = [x.strip() for x in args.course_filter.split(",") if x.strip()] if args.course_filter else None
    prefix_filter = [x.strip() for x in args.prefix_filter.split(",") if x.strip()] if args.prefix_filter else None

    scanner = UnifiedCourseScanner(
        storage_dir=out_dir,
        faculty=args.faculty,
        folder_id=args.folder_id,
        skip_supabase=args.skip_supabase,
        dry_run=args.dry_run,
        use_gdrive_cli=args.use_gdrive_cli,
        course_filter=course_filter,
        prefix_filter=prefix_filter,
        skip_existing=args.skip_existing,
        save_local=save_local,
    )
    scanner.run()

if __name__ == "__main__":
    main()
