import hashlib
import io
import math
import os
import secrets
import stat
from datetime import timedelta, timezone, datetime
from pathlib import Path

import httpx
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageDraw, ImageOps

from config import BACKEND_DIR
from models import Complaint, Evidence

def _resolve_upload_root() -> Path:
    raw = os.getenv("UPLOAD_DIR", "").strip()
    if not raw:
        return BACKEND_DIR / "uploads"
    p = Path(raw)
    return p if p.is_absolute() else (BACKEND_DIR / p)


ROOT = _resolve_upload_root()
MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 40_000_000
MAX_DIMENSION = 10_000
ALLOWED_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})
ALLOWED_KINDS = frozenset({"citizen", "inspection", "before", "after"})
ALLOWED_SERVE_SUFFIXES = frozenset({".jpg", ".public.jpg"})
_ALL_SUFFIXES = (".orig", ".jpg", ".public.jpg")
IST = timezone(timedelta(hours=5, minutes=30))
CLOCK_SKEW_SECONDS = 600
EXIF_CLOCK_SKEW_SECONDS = 86_400

# Configurable perceptual Hamming-distance threshold for 64-bit dHash near-duplicate alerts.
# NOTE: Advisory only — resized/recompressed copies typically fall <= 5; cropped images vary widely
# and are evaluated separately rather than claimed as reliably caught.
def get_dhash_threshold() -> int:
    raw = os.getenv("EVIDENCE_DHASH_THRESHOLD", "5")
    try:
        val = int(raw)
        return val if 0 <= val <= 20 else 5
    except ValueError:
        return 5


_EDITING_SOFTWARE_TOKENS = (
    "photoshop", "gimp", "lightroom", "snapseed", "picsart", "canva",
    "pixelmator", "affinity", "paint.net", "corel", "illustrator", "adobe",
)


def compute_dhash(img: Image.Image) -> tuple[str, bool]:
    """Deterministic 64-bit perceptual difference hash (Pillow only).

    Returns (hex_16, is_informative). Uniform/flat images (very low contrast) are marked
    non-informative so two different solid-color photos never trigger false near-duplicate alerts.
    """
    gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(gray.tobytes())
    spread = (max(pixels) - min(pixels)) if pixels else 0
    bits = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    h = f"{bits:016x}"
    pop = bits.bit_count()
    is_informative = spread >= 8 and 4 <= pop <= 60
    return h, is_informative


def hamming_distance(h1: str | None, h2: str | None) -> int | None:
    """Return Hamming distance (0..64) between two 16-hex-char dHashes, or None if invalid."""
    if not (isinstance(h1, str) and isinstance(h2, str) and len(h1) == 16 and len(h2) == 16):
        return None
    try:
        return (int(h1, 16) ^ int(h2, 16)).bit_count()
    except ValueError:
        return None


def _rational_to_float(val) -> float | None:
    try:
        if isinstance(val, tuple) and len(val) == 2:
            return float(val[0]) / float(val[1]) if val[1] else None
        return float(val)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms_to_decimal(dms, ref: str | None) -> float | None:
    if not isinstance(dms, (tuple, list)) or len(dms) != 3:
        return None
    deg = _rational_to_float(dms[0])
    minutes = _rational_to_float(dms[1])
    sec = _rational_to_float(dms[2])
    if deg is None or minutes is None or sec is None:
        return None
    dec = deg + minutes / 60.0 + sec / 3600.0
    if isinstance(ref, str) and ref.strip().upper() in ("S", "W"):
        dec = -dec
    if not math.isfinite(dec):
        return None
    return dec


def _parse_exif_datetime(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().split("\x00")[0]
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def inspect_exif(
    raw_img: Image.Image,
    *,
    submitted_lat: float | None = None,
    submitted_lng: float | None = None,
    complaint_lat: float | None = None,
    complaint_lng: float | None = None,
    captured_utc: datetime | None = None,
    received_utc: datetime | None = None,
) -> tuple[dict, list[str]]:
    """Inspect original uploaded image EXIF metadata BEFORE transpose/derived copies strip it.

    Guarantees:
    - Missing EXIF emits `exif_missing` (informational only — NEVER treated as fraud).
    - EXIF is client-editable and never treated as cryptographic proof.
    - Returned metadata dict omits raw precise GPS coordinates to avoid accidental leakage.
    """
    exif_flags: list[str] = []
    meta: dict = {
        "present": False,
        "has_datetime_original": False,
        "has_gps": False,
        "has_software": False,
        "software_editor_match": False,
        "trust_note": "exif_can_be_edited_not_cryptographic_proof",
    }
    try:
        exif = raw_img.getexif()
    except Exception:
        exif = None

    if not exif or len(exif) == 0:
        meta["note"] = "missing_exif_is_not_fraud"
        meta["advisory_flags"] = ["exif_missing"]
        return meta, []

    meta["present"] = True

    # Software tag (305 / 0x0131)
    software = exif.get(305)
    if isinstance(software, str) and software.strip():
        sw_clean = software.strip().split("\x00")[0][:120]
        meta["has_software"] = True
        meta["software"] = sw_clean
        sw_low = sw_clean.lower()
        if any(tok in sw_low for tok in _EDITING_SOFTWARE_TOKENS):
            meta["software_editor_match"] = True
            exif_flags.append("exif_software_edited")

    # DateTimeOriginal (tag 36867 in Exif SubIFD 0x8769, fallback to root tag 36867 or 306 DateTime)
    dto_raw = exif.get(36867)
    try:
        exif_ifd = exif.get_ifd(0x8769)
        if exif_ifd and exif_ifd.get(36867):
            dto_raw = exif_ifd.get(36867)
    except Exception:
        pass
    if not dto_raw:
        dto_raw = exif.get(306)
    dto = _parse_exif_datetime(dto_raw)
    if dto is not None:
        meta["has_datetime_original"] = True
        meta["datetime_original"] = dto.isoformat()
        if captured_utc is not None and abs((dto - captured_utc).total_seconds()) > CLOCK_SKEW_SECONDS:
            exif_flags.append("exif_time_mismatch")
        elif received_utc is not None and abs((dto - received_utc).total_seconds()) > EXIF_CLOCK_SKEW_SECONDS:
            exif_flags.append("exif_time_mismatch")

    # GPS IFD (0x8825)
    exif_lat = None
    exif_lng = None
    try:
        gps_ifd = exif.get_ifd(0x8825)
        if gps_ifd:
            exif_lat = _dms_to_decimal(gps_ifd.get(2), gps_ifd.get(1))
            exif_lng = _dms_to_decimal(gps_ifd.get(4), gps_ifd.get(3))
    except Exception:
        pass
    if exif_lat is not None and exif_lng is not None and (-90 <= exif_lat <= 90) and (-180 <= exif_lng <= 180):
        meta["has_gps"] = True
        if submitted_lat is not None and submitted_lng is not None:
            dist = round(metres(exif_lat, exif_lng, submitted_lat, submitted_lng), 1)
            meta["gps_delta_submitted_m"] = dist
            if dist > 200:
                exif_flags.append("exif_gps_mismatch")
        elif complaint_lat is not None and complaint_lng is not None:
            dist = round(metres(exif_lat, exif_lng, complaint_lat, complaint_lng), 1)
            meta["gps_delta_complaint_m"] = dist
            if dist > 200:
                exif_flags.append("exif_gps_mismatch")

    return meta, list(dict.fromkeys(exif_flags))


def metres(a, b, c, d) -> float:
    p1, p2 = math.radians(a), math.radians(c)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(d - b) / 2) ** 2
    h = min(1.0, max(0.0, h))
    return 12742000 * math.asin(math.sqrt(h))


def geocode(lat: float, lng: float) -> str:
    key = os.getenv("GOOGLE_MAPS_API_KEY")
    if key:
        try:
            r = httpx.get("https://maps.googleapis.com/maps/api/geocode/json",
                          params={"latlng": f"{lat},{lng}", "key": key}, timeout=10)
            return r.json()["results"][0]["formatted_address"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            pass
    return f"{lat:.5f}, {lng:.5f}"


def read_image_with_exif(file: UploadFile, *, exif_ctx: dict | None = None) -> tuple[bytes, Image.Image, dict, list[str]]:
    """Read and strictly decode image bytes, extracting EXIF before exif_transpose strips it."""
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file_too_large")
    if not data:
        raise HTTPException(400, "invalid_image")
    try:
        with Image.open(io.BytesIO(data)) as raw_img:
            if raw_img.format not in ALLOWED_FORMATS:
                raise ValueError("unsupported_format")
            if (
                raw_img.width <= 0
                or raw_img.height <= 0
                or raw_img.width > MAX_DIMENSION
                or raw_img.height > MAX_DIMENSION
                or raw_img.width * raw_img.height > MAX_PIXELS
            ):
                raise ValueError("invalid_dimensions")
            raw_img.load()
            exif_meta, exif_flags = inspect_exif(raw_img, **(exif_ctx or {}))
            img = ImageOps.exif_transpose(raw_img).convert("RGB")
    except Exception:
        raise HTTPException(400, "invalid_image")
    return data, img, exif_meta, exif_flags


def read_image(file: UploadFile) -> tuple[bytes, Image.Image]:
    """Backward-compatible strict image reader returning (raw_bytes, transposed_rgb_image)."""
    data, img, _, _ = read_image_with_exif(file)
    return data, img


def _write_exclusive(target: Path, writer) -> None:
    """Create a new evidence file atomically without overwriting or following symlinks."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(target), flags, 0o600)
    created = True
    try:
        if os.name == "posix" and hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            writer(fh)
            fh.flush()
            os.fsync(fh.fileno())
        created = False
    finally:
        if fd >= 0:
            os.close(fd)
        if created:
            try:
                target.unlink()
            except OSError:
                pass


def cleanup_files(path_prefix: str | None) -> None:
    """Best-effort cleanup of newly written files after a failed/rejected upload."""
    if not isinstance(path_prefix, str) or not path_prefix or "\x00" in path_prefix:
        return
    root_resolved = ROOT.resolve()
    for suffix in _ALL_SUFFIXES:
        candidate = Path(f"{path_prefix}{suffix}")
        try:
            if candidate.is_symlink():
                continue
            resolved = candidate.resolve()
            if not resolved.is_relative_to(root_resolved):
                continue
            resolved.unlink()
        except OSError:
            pass


def resolve_evidence_file(path_prefix: str | None, suffix: str) -> Path:
    """Resolve a stored evidence file strictly inside ROOT, refusing .orig and symlinks."""
    if suffix not in ALLOWED_SERVE_SUFFIXES:
        raise HTTPException(404, "not_found")
    if not isinstance(path_prefix, str) or not path_prefix or "\x00" in path_prefix:
        raise HTTPException(404, "not_found")
    root_resolved = ROOT.resolve()
    raw_candidate = Path(f"{path_prefix}{suffix}")
    candidate = raw_candidate if raw_candidate.is_absolute() else (root_resolved / raw_candidate)
    try:
        if candidate.is_symlink():
            raise HTTPException(404, "not_found")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root_resolved):
            raise HTTPException(404, "not_found")
        for parent in candidate.parents:
            if parent.resolve() == root_resolved:
                break
            if parent.is_symlink():
                raise HTTPException(404, "not_found")
        st = resolved.lstat()
        if not stat.S_ISREG(st.st_mode):
            raise HTTPException(404, "not_found")
    except HTTPException:
        raise
    except OSError:
        raise HTTPException(404, "not_found")
    return resolved


def _stamp(img: Image.Image, lines: list[str]) -> Image.Image:
    img = img.copy()
    img.thumbnail((1600, 1600))
    if img.width < 640:
        img = img.resize((640, round(img.height * 640 / img.width)))
    draw = ImageDraw.Draw(img)
    size = max(14, img.width // 45)
    h = (size + 6) * len(lines) + 12
    draw.rectangle([0, img.height - h, img.width, img.height], fill=(0, 0, 0))
    for i, line in enumerate(lines):
        draw.text((10, img.height - h + 6 + i * (size + 6)), line, fill="white", font_size=size)
    return img


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _watermark_lines(ref: str, received_utc: datetime) -> list[str]:
    received_ist = _to_utc(received_utc).astimezone(IST)
    return [
        f"Complaint ID: {ref}",
        f"Server Received: {received_ist:%d-%m-%Y   %I:%M %p} IST",
    ]


def _validate_gps(lat, lng, accuracy) -> None:
    if lat is not None:
        if not isinstance(lat, (int, float)) or isinstance(lat, bool) or not math.isfinite(lat) or not (-90 <= lat <= 90):
            raise HTTPException(400, "invalid_gps")
    if lng is not None:
        if not isinstance(lng, (int, float)) or isinstance(lng, bool) or not math.isfinite(lng) or not (-180 <= lng <= 180):
            raise HTTPException(400, "invalid_gps")
    if accuracy is not None:
        if not isinstance(accuracy, (int, float)) or isinstance(accuracy, bool) or not math.isfinite(accuracy) or accuracy < 0:
            raise HTTPException(400, "invalid_gps")


def find_near_duplicates(dhash: str | None, existing_rows: list, *, threshold: int | None = None, exclude_sha: str | None = None) -> list[dict]:
    """Return advisory near-duplicate matches using 64-bit dHash Hamming distance."""
    if not dhash or len(dhash) != 16:
        return []
    try:
        pop = int(dhash, 16).bit_count()
    except ValueError:
        return []
    if not (4 <= pop <= 60):
        return []
    thr = get_dhash_threshold() if threshold is None else threshold
    matches: list[dict] = []
    for row in existing_rows:
        other_hash = getattr(row, "dhash", None)
        other_sha = getattr(row, "sha256", None)
        other_meta = getattr(row, "exif_meta", None)
        if not other_hash:
            continue
        if isinstance(other_meta, dict) and other_meta.get("dhash_informative") is False:
            continue
        if exclude_sha and other_sha == exclude_sha:
            continue
        dist = hamming_distance(dhash, other_hash)
        if dist is not None and dist <= thr:
            matches.append({
                "evidence_id": getattr(row, "id", None),
                "complaint_id": getattr(row, "complaint_id", None),
                "kind": getattr(row, "kind", None),
                "distance": dist,
                "threshold": thr,
            })
    matches.sort(key=lambda m: (m["distance"], m["evidence_id"] or 0))
    return matches[:5]


def load_candidate_hashes(
    db,
    *,
    complaint_id: int | None = None,
    lookback_days: int = 180,
    max_rows: int = 500,
) -> list[Evidence]:
    """Bounded query for perceptual near-duplicate screening (avoids unbounded full-table scans).

    Always includes evidence from the same complaint plus the most recent `max_rows` hashed rows
    within `lookback_days`.
    """
    from sqlalchemy import or_

    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=max(1, lookback_days))
    q = db.query(Evidence).filter(Evidence.dhash.is_not(None))
    if complaint_id is not None:
        q = q.filter(or_(Evidence.complaint_id == complaint_id, Evidence.received_at >= cutoff))
    else:
        q = q.filter(Evidence.received_at >= cutoff)
    return q.order_by(Evidence.id.desc()).limit(max(50, max_rows)).all()


def compare_before_after(before_ev: Evidence | None, after_ev: Evidence | None) -> dict:
    """Honest, local Pillow-only advisory before/after evidence comparison.

    Classifies comparison strictly into:
    - `insufficient`: missing before or after photo or unreadable file
    - `suspicious`: identical SHA-256, near-identical dHash, or severe metadata/cropping mismatch
    - `uncertain`: partial/weak visual difference, missing EXIF/GPS metadata, or low contrast
    - `matched`: distinct photos from compatible frame/location showing visual change (still advisory)

    Never claims AI conclusively proved physical repair.
    """
    if before_ev is None or after_ev is None:
        return {
            "status": "insufficient",
            "advisory_only": True,
            "conclusive_proof": False,
            "signals": ["missing_before_or_after_photo"],
            "dhash_distance": None,
            "luminance_delta": None,
            "human_review_required": True,
        }

    signals: list[str] = []
    if before_ev.sha256 and after_ev.sha256 and before_ev.sha256 == after_ev.sha256:
        return {
            "status": "suspicious",
            "advisory_only": True,
            "conclusive_proof": False,
            "signals": ["identical_sha256_reuse"],
            "dhash_distance": 0,
            "luminance_delta": 0.0,
            "human_review_required": True,
        }

    dist = hamming_distance(before_ev.dhash, after_ev.dhash)
    if dist is not None and dist <= get_dhash_threshold():
        signals.append("near_identical_perceptual_hash")

    before_flags = set(before_ev.flags or [])
    after_flags = set(after_ev.flags or [])
    if "exif_software_edited" in before_flags or "exif_software_edited" in after_flags:
        signals.append("editing_software_exif_detected")
    if "gps_mismatch" in after_flags:
        signals.append("after_gps_mismatch")
    if "clock_mismatch" in after_flags:
        signals.append("after_clock_mismatch")

    lum_delta: float | None = None
    aspect_diff: float | None = None
    try:
        bp = resolve_evidence_file(before_ev.path, ".jpg") if before_ev.path else None
        ap = resolve_evidence_file(after_ev.path, ".jpg") if after_ev.path else None
        if bp and ap and bp.exists() and ap.exists():
            with Image.open(bp) as bi, Image.open(ap) as ai:
                bi_rgb = ImageOps.exif_transpose(bi).convert("L")
                ai_rgb = ImageOps.exif_transpose(ai).convert("L")
                br = bi_rgb.width / max(1, bi_rgb.height)
                ar = ai_rgb.width / max(1, ai_rgb.height)
                aspect_diff = abs(br - ar) / max(br, ar, 0.01)
                if aspect_diff > 0.35:
                    signals.append("suspicious_crop_or_aspect_mismatch")
                b_small = list(bi_rgb.resize((32, 32), Image.Resampling.BILINEAR).tobytes())
                a_small = list(ai_rgb.resize((32, 32), Image.Resampling.BILINEAR).tobytes())
                mad = sum(abs(x - y) for x, y in zip(b_small, a_small)) / len(b_small)
                lum_delta = round(mad / 255.0, 4)
        else:
            signals.append("source_file_unavailable_for_pixel_diff")
    except Exception:
        signals.append("pixel_comparison_failed")

    if "exif_missing" in after_flags or "gps_missing" in after_flags:
        signals.append("missing_metadata_advisory")

    if (
        "near_identical_perceptual_hash" in signals
        or "editing_software_exif_detected" in signals
        or "after_gps_mismatch" in signals
        or "suspicious_crop_or_aspect_mismatch" in signals
    ):
        status = "suspicious"
    elif (
        lum_delta is None
        or lum_delta < 0.03
        or "missing_metadata_advisory" in signals
        or "after_clock_mismatch" in signals
        or "pixel_comparison_failed" in signals
    ):
        status = "uncertain"
    else:
        status = "matched"

    return {
        "status": status,
        "advisory_only": True,
        "conclusive_proof": False,
        "signals": signals,
        "dhash_distance": dist,
        "luminance_delta": lum_delta,
        "aspect_ratio_delta": round(aspect_diff, 3) if aspect_diff is not None else None,
        "human_review_required": status in ("suspicious", "uncertain"),
    }


def apply_near_duplicate_flag(db, e: Evidence) -> list[dict]:
    """Attach advisory `near_duplicate_photo` flag consistently across citizen, officer, and verifier uploads.

    Never auto-rejects or deletes uncertain evidence; guards against low-entropy solid images.
    """
    if not e.dhash or not (e.exif_meta or {}).get("dhash_informative", True):
        return []
    existing_hashed = load_candidate_hashes(db, complaint_id=e.complaint_id)
    near = find_near_duplicates(e.dhash, existing_hashed, exclude_sha=e.sha256)
    if near:
        flags_list = list(e.flags or [])
        if "near_duplicate_photo" not in flags_list:
            flags_list.append("near_duplicate_photo")
        e.flags = flags_list
    return near


def save(file: UploadFile, c: Complaint, kind: str, user=None, lat=None, lng=None, accuracy=None,
         captured_at: datetime | None = None, check_duplicate=None) -> Evidence:
    """Keep the untouched original, a staff copy with full stamp, and a public copy without GPS.

    Extracts EXIF metadata before transpose/derived copies strip it, and computes a
    deterministic 64-bit dHash for advisory near-duplicate review.
    """
    if kind not in ALLOWED_KINDS:
        raise ValueError("invalid_evidence_kind")
    _validate_gps(lat, lng, accuracy)
    cid = c.id
    c_lat = c.latitude
    c_lng = c.longitude
    uid = user.id if user else None
    received_utc = datetime.now(timezone.utc)
    captured_utc = _to_utc(captured_at) if captured_at is not None else None
    data, img, exif_meta, exif_flags = read_image_with_exif(
        file,
        exif_ctx={
            "submitted_lat": lat,
            "submitted_lng": lng,
            "complaint_lat": c_lat,
            "complaint_lng": c_lng,
            "captured_utc": captured_utc,
            "received_utc": received_utc,
        },
    )
    digest = hashlib.sha256(data).hexdigest()
    dhash, dhash_informative = compute_dhash(img)
    exif_meta = dict(exif_meta or {})
    exif_meta["dhash_informative"] = dhash_informative
    ref = f"GRV-{1000 + cid}"
    root_resolved = ROOT.resolve()
    folder = ROOT / ref
    if folder.is_symlink() or not folder.resolve().is_relative_to(root_resolved):
        raise HTTPException(400, "invalid_path")
    flags: list[str] = list(exif_flags)
    if captured_utc is not None and abs((received_utc - captured_utc).total_seconds()) > CLOCK_SKEW_SECONDS:
        flags.append("clock_mismatch")
    place = geocode(lat, lng) if (lat is not None and lng is not None) else ""
    if kind in ("before", "after"):
        if c_lat is None or c_lng is None:
            flags.append("no_complaint_gps")
        elif lat is None or lng is None:
            flags.append("gps_missing")
        elif metres(lat, lng, c_lat, c_lng) > 200:
            flags.append("gps_mismatch")
        if accuracy and accuracy > 100:
            flags.append("low_gps_accuracy")
    flags = list(dict.fromkeys(flags))
    head = _watermark_lines(ref, received_utc)
    gps = [
        f"Device GPS (unverified): {lat:.6f}, {lng:.6f}",
        f"Location: {place.encode('ascii', 'ignore').decode()}",
    ] if (lat is not None and lng is not None) else []
    staff_img = _stamp(img, head + gps)
    public_img = _stamp(img, head)

    if check_duplicate is not None and check_duplicate(digest):
        raise HTTPException(409, "duplicate_photo")

    if folder.is_symlink() or not folder.resolve().is_relative_to(root_resolved):
        raise HTTPException(400, "invalid_path")
    folder.mkdir(parents=True, exist_ok=True)
    base: Path | None = None
    for _ in range(5):
        candidate = folder / secrets.token_hex(16)
        try:
            _write_exclusive(Path(f"{candidate}.orig"), lambda fh: fh.write(data))
            base = candidate
            break
        except FileExistsError:
            continue
    if base is None:
        raise RuntimeError("failed_to_allocate_evidence_filename")
    try:
        _write_exclusive(Path(f"{base}.jpg"), lambda fh: staff_img.save(fh, format="JPEG", quality=85))
        _write_exclusive(Path(f"{base}.public.jpg"), lambda fh: public_img.save(fh, format="JPEG", quality=85))
    except Exception:
        cleanup_files(str(base))
        raise
    return Evidence(
        complaint_id=cid,
        user_id=uid,
        kind=kind,
        path=str(base),
        sha256=digest,
        dhash=dhash,
        exif_meta=exif_meta,
        latitude=lat,
        longitude=lng,
        accuracy=accuracy,
        location_text=place,
        captured_at=captured_utc.replace(tzinfo=None) if captured_utc is not None else None,
        received_at=received_utc.replace(tzinfo=None),
        flags=flags,
    )
