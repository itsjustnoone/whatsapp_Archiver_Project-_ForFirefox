"""
WhatsApp Archiver - Desktop GUI edition (Firefox)

Install once:
    pip install selenium customtkinter pystray pillow

The core automation code (everything between the two banner comments) is the original
script, unchanged. The GUI section at the bottom only connects print output, the save
folder, and file-saved events to the window.
"""
import selenium.webdriver.firefox.webdriver
import selenium.webdriver.firefox.service
import selenium.webdriver.firefox.options
import json
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, ttk

import customtkinter as ctk
import pystray
from PIL import Image, ImageDraw, ImageTk

# =====================================================================
# CORE AUTOMATION CODE (original, untouched)
# =====================================================================
import base64
import os
import re
import time
from selenium import webdriver
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.firefox.options import Options

# 1. Folders & persistent Firefox profile setup
BASE_DIR = os.path.abspath(".")
DOWNLOAD_FOLDER = os.path.join(BASE_DIR, "WhatsApp_Archive")
PROFILE_FOLDER = os.path.join(BASE_DIR, "Firefox_WhatsApp_Profile")

os.makedirs(DOWNLOAD_FOLDER, exist_ok=True)
os.makedirs(PROFILE_FOLDER, exist_ok=True)

# 2. Configure Official Firefox with saved session & direct PDF downloads
options = Options()
options.add_argument("-profile")
options.add_argument(PROFILE_FOLDER)

options.set_preference("browser.download.folderList", 2)
options.set_preference("browser.download.dir", DOWNLOAD_FOLDER)
options.set_preference("browser.download.useDownloadDir", True)
options.set_preference(
    "browser.helperApps.neverAsk.saveToDisk",
    "application/pdf,image/jpeg,image/png,image/webp,application/octet-stream",
)
options.set_preference("pdfjs.disabled", True)
# Extra safety-net prefs: never prompt, never open PDFs inline, never pop the download panel
options.set_preference("browser.download.always_ask_before_handling_new_types", False)
options.set_preference("browser.download.open_pdf_attachments_inline", False)
options.set_preference("browser.download.manager.showWhenStarting", False)
options.set_preference("browser.download.alwaysOpenPanel", False)
options.set_preference("browser.helperApps.alwaysAsk.force", False)


def get_row_id(row):
    """Get unique identifier for each message row."""
    try:
        el = row.find_element(By.CSS_SELECTOR, "[data-id]")
        return el.get_attribute("data-id")
    except Exception:
        return ""


def get_row_ids(row):
    """Get all data-id attributes inside a row (albums can contain multiple data-ids)."""
    ids = []
    try:
        for el in row.find_elements(By.CSS_SELECTOR, "[data-id]"):
            did = el.get_attribute("data-id")
            if did and did not in ids:
                ids.append(did)
    except Exception:
        pass
    return ids


def find_row_by_id(driver, target_id):
    """Re-locate row dynamically to prevent StaleElementReferenceException."""
    try:
        el = driver.find_element(By.CSS_SELECTOR, f"[data-id='{target_id}']")
        return el.find_element(By.XPATH, "./ancestor::div[@role='row']")
    except Exception:
        return None


def get_media_images_in_row(row):
    """Return all actual media blob images in a row (excluding tiny profile avatars)."""
    media_imgs = []
    seen_srcs = set()
    try:
        for img in row.find_elements(By.CSS_SELECTOR, "img[src^='blob:']"):
            try:
                size = img.size
                src = img.get_attribute("src")
                if size.get("width", 0) >= 70 and size.get("height", 0) >= 70:
                    if src and src not in seen_srcs:
                        seen_srcs.add(src)
                        media_imgs.append(img)
            except Exception:
                pass
    except Exception:
        pass
    return media_imgs


def get_album_plus_count(row):
    """Detect '+N' badge on an album tile if more than 4 images exist."""
    try:
        txt = row.text or ""
        matches = re.findall(r"\+\s*(\d+)", txt)
        if matches:
            return max(int(m) for m in matches)
    except Exception:
        pass
    return 0


def collect_album_images_via_lightbox(driver, row, saved_blob_srcs, base_ts):
    """
    Open the image lightbox on an album to capture all images including hidden ones behind '+N',
    then close the lightbox cleanly.
    """
    saved_files = []
    imgs = get_media_images_in_row(row)
    if not imgs:
        return saved_files

    try:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", imgs[0])
        time.sleep(0.3)
        imgs[0].click()
        time.sleep(1.0)

        visited_viewer_srcs = set()
        max_steps = 25  # Safety guard for large albums

        for step in range(1, max_steps + 1):
            viewer_imgs = driver.find_elements(
                By.CSS_SELECTOR,
                "div[data-animate-modal-popup='true'] img[src^='blob:'], "
                "div[role='dialog'] img[src^='blob:'], "
                "img[src^='blob:']",
            )

            best_img = None
            best_area = 0
            for vimg in viewer_imgs:
                try:
                    if not vimg.is_displayed():
                        continue
                    s = vimg.size
                    area = s.get("width", 0) * s.get("height", 0)
                    if area > best_area and s.get("width", 0) >= 150:
                        best_area = area
                        best_img = vimg
                except Exception:
                    pass

            if best_img:
                vsrc = best_img.get_attribute("src")
                if vsrc and vsrc not in visited_viewer_srcs:
                    visited_viewer_srcs.add(vsrc)
                    filename = f"{base_ts}_{len(saved_files) + 1}_image.jpg"
                    full_path = os.path.join(DOWNLOAD_FOLDER, filename)
                    if save_blob_image(driver, best_img, full_path) and os.path.getsize(full_path) > 0:
                        saved_files.append(filename)
                        saved_blob_srcs.add(vsrc)
                        print(f"[SAVED] (Album #{len(saved_files)}) Verified on disk: {filename}")

            # Try clicking Next arrow in lightbox or pressing ArrowRight
            next_btns = driver.find_elements(
                By.CSS_SELECTOR,
                "span[data-icon='chevron-right-alt'], span[data-icon='chevron-right'], "
                "button[aria-label*='Next'], button[aria-label*='التالي']",
            )
            clicked_next = False
            for nbtn in next_btns:
                try:
                    if nbtn.is_displayed():
                        nbtn.click()
                        clicked_next = True
                        break
                except Exception:
                    pass

            if not clicked_next:
                ActionChains(driver).send_keys(Keys.ARROW_RIGHT).perform()

            time.sleep(0.7)

            # Check if image changed; if we cycled or reached the end, stop
            after_imgs = driver.find_elements(By.CSS_SELECTOR, "img[src^='blob:']")
            after_srcs = set()
            for aimg in after_imgs:
                try:
                    if aimg.is_displayed() and aimg.size.get("width", 0) >= 150:
                        asrc = aimg.get_attribute("src")
                        if asrc:
                            after_srcs.add(asrc)
                except Exception:
                    pass

            if after_srcs and after_srcs.issubset(visited_viewer_srcs) and step > 1:
                break

    except Exception as e:
        print(f"[WARN] Lightbox album capture issue: {e}")
    finally:
        try:
            ActionChains(driver).send_keys(Keys.ESCAPE).perform()
            time.sleep(0.5)
        except Exception:
            pass

    return saved_files


def get_active_chat_title(driver):
    """Capture the title/name of the currently open chat so it can be reopened after refresh."""
    header_selectors = [
        "#main header span[dir='auto']",
        "#main header div[role='button'] span[title]",
        "header span[title]",
    ]
    for sel in header_selectors:
        try:
            els = driver.find_elements(By.CSS_SELECTOR, sel)
            for el in els:
                txt = (el.get_attribute("title") or el.text or "").strip()
                if txt and len(txt) < 120:
                    return txt
        except Exception:
            pass
    return ""


def reopen_chat_by_title(driver, chat_title, timeout=35):
    """Re-open the previously active chat after a page refresh."""
    if not chat_title:
        return False

    start = time.time()
    while time.time() - start < timeout:
        if driver.find_elements(By.CSS_SELECTOR, "footer div[contenteditable='true']"):
            current_title = get_active_chat_title(driver)
            if current_title == chat_title:
                return True
        time.sleep(1)

    try:
        candidates = driver.find_elements(
            By.XPATH,
            f"//div[@id='pane-side']//span[@title={repr(chat_title)}] | //div[@id='pane-side']//span[normalize-space()={repr(chat_title)}]",
        )
        for cand in candidates:
            try:
                if cand.is_displayed():
                    cand.click()
                    time.sleep(1.5)
                    return True
            except Exception:
                pass
    except Exception:
        pass

    try:
        search_boxes = driver.find_elements(
            By.CSS_SELECTOR,
            "div[contenteditable='true'][data-tab='3'], div[aria-label*='Search'], div[aria-label*='بحث']",
        )
        if search_boxes:
            box = search_boxes[0]
            box.click()
            time.sleep(0.3)
            driver.execute_script(
                """
                const el = arguments[0];
                const text = arguments[1];
                el.focus();
                document.execCommand('selectAll', false, null);
                document.execCommand('delete', false, null);
                document.execCommand('insertText', false, text);
                """,
                box,
                chat_title,
            )
            time.sleep(1.2)
            results = driver.find_elements(
                By.XPATH,
                f"//div[@id='pane-side']//span[@title={repr(chat_title)}] | //div[@id='pane-side']//span[normalize-space()={repr(chat_title)}]",
            )
            for res in results:
                try:
                    if res.is_displayed():
                        res.click()
                        time.sleep(1.5)
                        return True
                except Exception:
                    pass
    except Exception as e:
        print(f"[WARN] Could not reopen chat '{chat_title}': {e}")

    return False


def wait_for_new_file(before_files, timeout=30):
    """Wait until a new file finishes downloading into DOWNLOAD_FOLDER."""
    start_time = time.time()
    while time.time() - start_time < timeout:
        current_files = set(os.listdir(DOWNLOAD_FOLDER))
        new_files = current_files - before_files
        valid_files = [f for f in new_files if not f.endswith(".part")]
        if valid_files:
            file_path = os.path.join(DOWNLOAD_FOLDER, valid_files[0])
            if os.path.getsize(file_path) > 0:
                return valid_files[0]
        time.sleep(0.5)
    return None


def save_blob_image(driver, img_element, save_path):
    """Extract image directly from browser memory."""
    try:
        src = img_element.get_attribute("src")
        if not src or not src.startswith("blob:"):
            return False

        b64_data = driver.execute_async_script(
            """
            var url = arguments[0];
            var callback = arguments[1];
            fetch(url).then(res => res.blob()).then(blob => {
                var reader = new FileReader();
                reader.onloadend = () => callback(reader.result.split(',')[1]);
                reader.readAsDataURL(blob);
            }).catch(() => callback(null));
            """,
            src,
        )
        if b64_data:
            with open(save_path, "wb") as f:
                f.write(base64.b64decode(b64_data))
            return True
    except Exception as e:
        print(f"[ERROR] Image save failed: {e}")
    return False


def is_reply_quote_open(driver, baseline_footer_height=None):
    """Check whether WhatsApp's quoted-reply banner is visible above the footer input."""
    quote_selectors = (
        "footer [data-testid='quoted-message'], "
        "footer [aria-label*='Cancel'], "
        "footer [aria-label*='إلغاء'], "
        "footer button[aria-label*='Close'], "
        "footer span[data-icon='x'], "
        "footer span[data-icon='close']"
    )
    if len(driver.find_elements(By.CSS_SELECTOR, quote_selectors)) > 0:
        return True

    if baseline_footer_height is not None:
        footers = driver.find_elements(By.CSS_SELECTOR, "footer")
        if footers:
            current_h = footers[-1].size.get("height", 0)
            if current_h > baseline_footer_height + 25:
                return True

    return False


def click_reply_from_open_menu(driver, baseline_footer_height):
    """Find and click the Reply option in any currently open context/dropdown menu."""
    time.sleep(0.5)
    reply_btns = driver.find_elements(
        By.XPATH,
        "//li[contains(., 'Reply') or contains(., 'رد')] | "
        "//div[@role='button'][contains(., 'Reply') or contains(., 'رد')] | "
        "//button[contains(., 'Reply') or contains(., 'رد')]",
    )
    for btn in reply_btns:
        try:
            if btn.is_displayed():
                btn.click()
                time.sleep(0.5)
                if is_reply_quote_open(driver, baseline_footer_height):
                    return True
        except Exception:
            pass
    return False


def open_quoted_reply(driver, target_id):
    """Open quoted reply on a specific message dynamically. Returns True only if quote banner opens."""
    row = find_row_by_id(driver, target_id)
    if not row:
        return False

    footers = driver.find_elements(By.CSS_SELECTOR, "footer")
    baseline_footer_height = footers[-1].size.get("height", 0) if footers else 0

    if is_reply_quote_open(driver, baseline_footer_height):
        return True

    bubbles = row.find_elements(By.CSS_SELECTOR, "div[data-id]")
    target = bubbles[0] if bubbles else row

    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target)
    time.sleep(0.3)

    row = find_row_by_id(driver, target_id)
    if not row:
        return False

    # 1. Hover over message row to reveal hover icons / menu arrow
    ActionChains(driver).move_to_element(row).perform()
    time.sleep(0.6)

    row = find_row_by_id(driver, target_id)
    if not row:
        return False

    quick_reply_icons = row.find_elements(
        By.CSS_SELECTOR,
        "span[data-icon='reply'], button[aria-label*='Reply'], button[aria-label*='رد']",
    )
    for idx in range(len(quick_reply_icons)):
        try:
            fresh_row = find_row_by_id(driver, target_id)
            if not fresh_row:
                break
            icons = fresh_row.find_elements(
                By.CSS_SELECTOR,
                "span[data-icon='reply'], button[aria-label*='Reply'], button[aria-label*='رد']",
            )
            if idx < len(icons) and icons[idx].is_displayed():
                icons[idx].click()
                time.sleep(0.5)
                if is_reply_quote_open(driver, baseline_footer_height):
                    return True
        except Exception:
            pass

    row = find_row_by_id(driver, target_id)
    if not row:
        return False

    arrows = row.find_elements(
        By.CSS_SELECTOR,
        "span[data-icon='down-context'], span[data-icon='ic-chevron-down'], button[aria-label*='Menu'], button[aria-label*='القائمة']",
    )
    for idx in range(len(arrows)):
        try:
            fresh_row = find_row_by_id(driver, target_id)
            if not fresh_row:
                break
            fresh_arrows = fresh_row.find_elements(
                By.CSS_SELECTOR,
                "span[data-icon='down-context'], span[data-icon='ic-chevron-down'], button[aria-label*='Menu'], button[aria-label*='القائمة']",
            )
            if idx < len(fresh_arrows) and fresh_arrows[idx].is_displayed():
                fresh_arrows[idx].click()
                if click_reply_from_open_menu(driver, baseline_footer_height):
                    return True
                ActionChains(driver).send_keys(Keys.ESCAPE).perform()
                time.sleep(0.3)
        except Exception:
            pass

    # 2. Right-click on a fresh bubble element to open context menu -> Reply
    try:
        fresh_row = find_row_by_id(driver, target_id)
        if fresh_row:
            fresh_bubbles = fresh_row.find_elements(By.CSS_SELECTOR, "div[data-id]")
            fresh_target = fresh_bubbles[0] if fresh_bubbles else fresh_row
            ActionChains(driver).move_to_element(fresh_target).context_click(fresh_target).perform()
            if click_reply_from_open_menu(driver, baseline_footer_height):
                return True
            ActionChains(driver).send_keys(Keys.ESCAPE).perform()
            time.sleep(0.3)
    except Exception:
        pass

    return False


def send_reply_once(driver, target_id, reply_text="تم الارشفة"):
    """Single attempt to quote-reply directly to the specific message without duplicating text."""
    row = find_row_by_id(driver, target_id)
    if not row:
        print("[WARN] Could not relocate message for reply.")
        return False

    if not open_quoted_reply(driver, target_id):
        print("[WARN] Could not open quoted Reply box on target message.")
        return False

    input_boxes = driver.find_elements(By.CSS_SELECTOR, "footer div[contenteditable='true']")
    if not input_boxes:
        print("[ERROR] Message input box not found.")
        return False

    input_box = input_boxes[-1]
    input_box.click()
    time.sleep(0.3)

    driver.execute_script(
        """
        const el = arguments[0];
        const text = arguments[1];
        el.focus();
        document.execCommand('selectAll', false, null);
        document.execCommand('delete', false, null);
        document.execCommand('insertText', false, text);
        """,
        input_box,
        reply_text,
    )
    time.sleep(0.4)

    send_btns = driver.find_elements(
        By.CSS_SELECTOR,
        "footer button[aria-label*='Send'], footer button[aria-label*='إرسال'], footer span[data-icon='send']",
    )
    sent = False
    for btn in reversed(send_btns):
        try:
            if btn.is_displayed():
                btn.click()
                sent = True
                break
        except Exception:
            pass

    if not sent:
        input_boxes = driver.find_elements(By.CSS_SELECTOR, "footer div[contenteditable='true']")
        if input_boxes:
            input_boxes[-1].send_keys(Keys.ENTER)

    time.sleep(0.8)
    return True


def reply_with_retry_and_refresh(driver, target_id, reply_text="تم الارشفة", max_attempts=3):
    """
    Retry sending reply every 8 seconds.
    After `max_attempts` (3) failed attempts, refresh the page and reopen the active chat.
    """
    for attempt in range(1, max_attempts + 1):
        try:
            if send_reply_once(driver, target_id, reply_text):
                return True
            print(f"[WARN] Reply attempt {attempt}/{max_attempts} failed.")
        except Exception as e:
            print(f"[ERROR] Reply attempt {attempt}/{max_attempts} exception: {e}")

        if attempt < max_attempts:
            print("[INFO] Waiting 8 seconds before retrying reply...")
            time.sleep(8)

    active_chat = get_active_chat_title(driver)
    print(f"[INFO] {max_attempts} reply attempts failed. Refreshing page... (Active chat: '{active_chat}')")
    driver.refresh()

    while True:
        if driver.find_elements(By.CSS_SELECTOR, "footer div[contenteditable='true']"):
            break
        time.sleep(1)

    time.sleep(2)
    if active_chat:
        reopened = reopen_chat_by_title(driver, active_chat)
        print(f"[INFO] Reopen chat '{active_chat}' status: {reopened}")
        time.sleep(2)

    try:
        if send_reply_once(driver, target_id, reply_text):
            return True
    except Exception as e:
        print(f"[ERROR] Post-refresh reply exception: {e}")

    return False


# =====================================================================
# PDF DOWNLOAD ENGINE (isolated)
# Strategy: arm a small JavaScript hook that intercepts WhatsApp's own
# blob download (anchor click), so the PDF bytes are captured straight from
# browser memory and written to DOWNLOAD_FOLDER. The browser never opens
# the PDF viewer or a preview tab. If interception is unavailable, the
# Firefox "save to disk" preferences act as a safety net.
# =====================================================================
PDF_CAPTURE_TIMEOUT = 75        # seconds to wait per trigger strategy
PDF_CHUNK_BYTES = 1_500_000     # bytes pulled from the browser per call
PDF_TEMP_SUFFIXES = (".part", ".tmp", ".crdownload", ".download")

PDF_DOWNLOAD_ICON_CSS = (
    "[data-icon*='download'], "
    "button[aria-label*='Download' i], [role='button'][aria-label*='Download' i], "
    "[role='button'][aria-label*='تنزيل'], [role='button'][aria-label*='تحميل'], "
    "button[aria-label*='تنزيل'], button[aria-label*='تحميل']"
)

PDF_MENU_ARROW_CSS = (
    "span[data-icon='down-context'], span[data-icon='ic-chevron-down'], "
    "[data-icon*='chevron-down'], [data-icon*='down-context'], "
    "button[aria-label*='Menu'], button[aria-label*='القائمة'], "
    "[role='button'][aria-label='Menu'], [role='button'][aria-label='القائمة']"
)

PDF_HOOK_ARM_JS = r"""
try { if (window.__waPdfHook && window.__waPdfHook.disarm) { window.__waPdfHook.disarm(); } } catch (e) {}

var S = { captured: null, error: null, blobs: {}, blockedOpen: 0 };
var origCreate = URL.createObjectURL;
var origClick = HTMLAnchorElement.prototype.click;
var origDispatch = EventTarget.prototype.dispatchEvent;
var origOpen = window.open;

function isDownloadAnchor(a) {
  try {
    return a && a.tagName === 'A' && a.href && a.href.indexOf('blob:') === 0 && a.hasAttribute('download');
  } catch (e) { return false; }
}

function capture(a) {
  if (S.captured) { return; }
  var href = a.href;
  var name = a.getAttribute('download') || '';
  var known = S.blobs[href];
  var p = known ? Promise.resolve(known) : fetch(href).then(function (r) { return r.blob(); });
  p.then(function (blob) {
    S.captured = { name: name, type: blob.type, size: blob.size, blob: blob };
  }).catch(function (err) {
    S.error = String(err);
    try { origClick.call(a); } catch (e2) {}   // let the browser save it normally
  });
}

URL.createObjectURL = function (obj) {
  var u = origCreate.apply(this, arguments);
  try { if (obj instanceof Blob) { S.blobs[u] = obj; } } catch (e) {}
  return u;
};
HTMLAnchorElement.prototype.click = function () {
  if (isDownloadAnchor(this)) { capture(this); return; }
  return origClick.apply(this, arguments);
};
EventTarget.prototype.dispatchEvent = function (ev) {
  try {
    if (ev && ev.type === 'click' && this instanceof HTMLAnchorElement && isDownloadAnchor(this)) {
      capture(this);
      return true;
    }
  } catch (e) {}
  return origDispatch.apply(this, arguments);
};
window.open = function () { S.blockedOpen++; return null; };

S.disarm = function () {
  try { URL.createObjectURL = origCreate; } catch (e) {}
  try { HTMLAnchorElement.prototype.click = origClick; } catch (e) {}
  try { EventTarget.prototype.dispatchEvent = origDispatch; } catch (e) {}
  try { window.open = origOpen; } catch (e) {}
  try { delete window.__waPdfHook; } catch (e) { window.__waPdfHook = undefined; }
};
window.__waPdfHook = S;
return true;
"""


def _pdf_click_element(driver, el):
    """Click an element normally, or via JavaScript if the normal click is blocked."""
    try:
        el.click()
        return True
    except Exception:
        pass
    try:
        driver.execute_script(
            "var e = arguments[0]; (e.closest('button, [role=button]') || e).click();", el
        )
        return True
    except Exception:
        return False


def _pdf_click_menu_download(driver):
    """Click the 'Download' entry of the currently open message menu (never 'Open')."""
    time.sleep(0.5)
    candidates = driver.find_elements(
        By.XPATH,
        "//*[self::li or self::button or @role='button' or @role='menuitem']"
        "[contains(., 'Download') or contains(., 'تنزيل') or contains(., 'تحميل')]",
    )
    for el in candidates:
        try:
            label = " ".join((el.text or "").split())
            if el.is_displayed() and 0 < len(label) <= 20:
                if _pdf_click_element(driver, el):
                    return True
        except Exception:
            pass
    return False


def _pdf_get_bubble(driver, target_id):
    row = find_row_by_id(driver, target_id)
    if not row:
        return None, None
    bubbles = row.find_elements(By.CSS_SELECTOR, "div[data-id]")
    return row, (bubbles[0] if bubbles else row)


def _pdf_trigger_card_icon(driver, target_id):
    """Strategy 1: click the small download arrow on the PDF card (does not open the file)."""
    row, bubble = _pdf_get_bubble(driver, target_id)
    if not row:
        return False
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", bubble)
    time.sleep(0.4)
    row = find_row_by_id(driver, target_id)
    if not row:
        return False
    for icon in row.find_elements(By.CSS_SELECTOR, PDF_DOWNLOAD_ICON_CSS):
        if _pdf_click_element(driver, icon):
            return True
    return False


def _pdf_trigger_menu(driver, target_id):
    """Strategy 2: hover the message, open its dropdown arrow, click 'Download'."""
    row, bubble = _pdf_get_bubble(driver, target_id)
    if not row:
        return False
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", bubble)
    time.sleep(0.3)
    ActionChains(driver).move_to_element(bubble).perform()
    time.sleep(0.6)

    row = find_row_by_id(driver, target_id)
    if not row:
        return False
    for arrow in row.find_elements(By.CSS_SELECTOR, PDF_MENU_ARROW_CSS):
        try:
            if not arrow.is_displayed():
                continue
            if not _pdf_click_element(driver, arrow):
                continue
            time.sleep(0.5)
            if _pdf_click_menu_download(driver):
                return True
            ActionChains(driver).send_keys(Keys.ESCAPE).perform()  # close only the menu we opened
            time.sleep(0.3)
        except Exception:
            pass
    return False


def _pdf_trigger_context_menu(driver, target_id):
    """Strategy 3: right-click the message and pick 'Download' from the context menu."""
    row, bubble = _pdf_get_bubble(driver, target_id)
    if not row:
        return False
    ActionChains(driver).move_to_element(bubble).context_click(bubble).perform()
    if _pdf_click_menu_download(driver):
        return True
    ActionChains(driver).send_keys(Keys.ESCAPE).perform()  # close only the menu we opened
    time.sleep(0.3)
    return False


def _pdf_stable_new_file(before_files, seen_sizes):
    """Safety net: detect a file the browser itself saved (ignores temp files, waits for stable size)."""
    try:
        current = set(os.listdir(DOWNLOAD_FOLDER))
    except Exception:
        return None
    for fname in current - before_files:
        if fname.lower().endswith(PDF_TEMP_SUFFIXES):
            continue
        try:
            size = os.path.getsize(os.path.join(DOWNLOAD_FOLDER, fname))
        except Exception:
            continue
        if size > 0 and seen_sizes.get(fname) == size:
            return fname
        seen_sizes[fname] = size
    return None


def _pdf_wait_for_result(driver, before_files, timeout):
    """Wait for either the intercepted blob ('blob') or a browser-saved file ('file')."""
    start = time.time()
    seen_sizes = {}
    while time.time() - start < timeout:
        try:
            state = driver.execute_script(
                "var s = window.__waPdfHook; return s ? {captured: !!s.captured, error: s.error || null} : null;"
            )
        except Exception:
            state = None
        if state and state.get("captured"):
            return "blob", None
        fname = _pdf_stable_new_file(before_files, seen_sizes)
        if fname:
            return "file", fname
        time.sleep(0.5)
    return None, None


def _pdf_unique_path(raw_name):
    """Build a safe, unique .pdf path inside DOWNLOAD_FOLDER."""
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", raw_name or "").strip().strip(".")
    if not name:
        name = f"{int(time.time())}_document.pdf"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    base, ext = os.path.splitext(name)
    path = os.path.join(DOWNLOAD_FOLDER, name)
    counter = 1
    while os.path.exists(path):
        path = os.path.join(DOWNLOAD_FOLDER, f"{base}_{int(time.time())}_{counter}{ext}")
        counter += 1
    return path


def _pdf_save_captured_blob(driver):
    """Stream the captured blob from the browser to disk in chunks and verify it is a real PDF."""
    info = driver.execute_script(
        "var c = window.__waPdfHook && window.__waPdfHook.captured;"
        "return c ? {name: c.name, size: c.size, type: c.type} : null;"
    )
    if not info or not info.get("size"):
        raise RuntimeError("Captured PDF data is empty.")

    total = int(info["size"])
    final_path = _pdf_unique_path(info.get("name"))
    tmp_path = final_path + ".tmp"
    try:
        with open(tmp_path, "wb") as f:
            offset = 0
            while offset < total:
                end = min(offset + PDF_CHUNK_BYTES, total)
                b64 = driver.execute_async_script(
                    """
                    var start = arguments[0], end = arguments[1], cb = arguments[2];
                    try {
                        var blob = window.__waPdfHook.captured.blob.slice(start, end);
                        var r = new FileReader();
                        r.onloadend = function () {
                            var s = r.result;
                            cb(typeof s === 'string' ? s.split(',')[1] : null);
                        };
                        r.onerror = function () { cb(null); };
                        r.readAsDataURL(blob);
                    } catch (e) { cb(null); }
                    """,
                    offset,
                    end,
                )
                if b64 is None:
                    raise RuntimeError(f"Failed reading PDF bytes {offset}-{end} from the browser.")
                f.write(base64.b64decode(b64))
                offset = end

        with open(tmp_path, "rb") as f:
            head = f.read(1024)
        if b"%PDF" not in head:
            raise RuntimeError("Captured data is not a valid PDF (missing %PDF header).")
        if os.path.getsize(tmp_path) != total:
            raise RuntimeError("PDF size on disk does not match the size received from the browser.")

        os.replace(tmp_path, final_path)
        return os.path.basename(final_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def _pdf_cleanup(driver, main_handle):
    """Close any stray tab/viewer a failed attempt may have opened, and return to WhatsApp."""
    try:
        for handle in driver.window_handles:
            if handle != main_handle:
                driver.switch_to.window(handle)
                driver.close()
        driver.switch_to.window(main_handle)
    except Exception as e:
        print(f"[PDF][WARN] Tab cleanup issue: {e}")

    try:
        overlays = driver.find_elements(
            By.CSS_SELECTOR, "div[role='dialog'], div[data-animate-modal-popup='true']"
        )
        if any(o.is_displayed() for o in overlays):
            ActionChains(driver).send_keys(Keys.ESCAPE).perform()
            time.sleep(0.4)
    except Exception:
        pass


def _download_pdf_impl(driver, target_id, before_files):
    main_handle = driver.current_window_handle
    strategies = [
        ("card download icon", _pdf_trigger_card_icon),
        ("message dropdown menu", _pdf_trigger_menu),
        ("right-click context menu", _pdf_trigger_context_menu),
    ]

    try:
        driver.set_script_timeout(60)
        driver.execute_script(PDF_HOOK_ARM_JS)

        for label, trigger in strategies:
            try:
                if not driver.execute_script("return !!window.__waPdfHook;"):
                    driver.execute_script(PDF_HOOK_ARM_JS)  # page was refreshed; re-arm
                triggered = trigger(driver, target_id)
            except Exception as e:
                print(f"[PDF][WARN] Strategy '{label}' raised an error: {e}")
                triggered = False

            if not triggered:
                print(f"[PDF] Strategy '{label}' not available, trying next...")
                continue

            print(f"[PDF] Download triggered via {label}. Waiting for data (up to {PDF_CAPTURE_TIMEOUT}s)...")
            kind, value = _pdf_wait_for_result(driver, before_files, PDF_CAPTURE_TIMEOUT)
            if kind == "blob":
                return _pdf_save_captured_blob(driver)
            if kind == "file":
                return value

            print(f"[PDF][WARN] No PDF data received after '{label}'.")
            _pdf_cleanup(driver, main_handle)

        return None
    finally:
        try:
            driver.execute_script(
                "try { if (window.__waPdfHook && window.__waPdfHook.disarm) { window.__waPdfHook.disarm(); } } catch (e) {}"
            )
        except Exception:
            pass
        _pdf_cleanup(driver, main_handle)
        try:
            driver.set_script_timeout(30)
        except Exception:
            pass


def download_pdf_safely(driver, target_id, before_files):
    """
    Download a PDF directly into DOWNLOAD_FOLDER without opening any viewer.
    Returns the saved file name, or None on failure. Never raises.
    """
    print(f"[PDF] Starting direct PDF download (message: {str(target_id)[:30]}...)")
    try:
        result = _download_pdf_impl(driver, target_id, before_files)
    except Exception as e:
        print(f"[PDF][ERROR] PDF download failed safely, script continues: {e}")
        return None

    if not result:
        print("[PDF][ERROR] All PDF download strategies failed. Skipping this PDF.")
    return result


def run_bot():
    print("=======================================================")
    print("[INFO] Launching Official Mozilla Firefox with persistent profile...")
    print(f"[INFO] Profile folder: {PROFILE_FOLDER}")
    driver = webdriver.Firefox(options=options)
    driver.get("https://whatsapp.com")
    print("[INFO] Scan QR code if first time (session will be saved). Open target chat.")
    print("=======================================================")

    while True:
        if driver.find_elements(By.CSS_SELECTOR, "footer div[contenteditable='true']"):
            break
        time.sleep(1)

    time.sleep(3)

    # Ignore all old messages & existing blob URLs
    processed_ids = set()
    saved_blob_srcs = set()
    for r in driver.find_elements(By.CSS_SELECTOR, "div[role='row']"):
        for rid in get_row_ids(r):
            processed_ids.add(rid)
        for img in get_media_images_in_row(r):
            src = img.get_attribute("src")
            if src:
                saved_blob_srcs.add(src)

    print(f"[READY] Ignored {len(processed_ids)} old messages. Waiting for NEW PDFs and Images...")

    while True:
        try:
            rows = driver.find_elements(By.CSS_SELECTOR, "div[role='row']")
            new_targets = []
            for row in rows:
                row_ids = get_row_ids(row)
                if not row_ids:
                    continue

                primary_rid = row_ids[0]
                text = row.text
                if "تم الارشفة" in text:
                    for rid in row_ids:
                        processed_ids.add(rid)
                    continue

                has_pdf = ".pdf" in text.lower()
                media_imgs = get_media_images_in_row(row)
                unsaved_imgs = [
                    img for img in media_imgs
                    if img.get_attribute("src") and img.get_attribute("src") not in saved_blob_srcs
                ]

                if has_pdf and primary_rid not in processed_ids:
                    new_targets.append((primary_rid, True, False))
                elif unsaved_imgs:
                    new_targets.append((primary_rid, False, True))
                elif primary_rid not in processed_ids and not media_imgs:
                    for rid in row_ids:
                        processed_ids.add(rid)

            for rid, has_pdf, has_img in new_targets:
                item_type = "PDF" if has_pdf else "IMAGE(S)"
                print(f"\n[DETECTED] New {item_type} received! Waiting for album/media to settle...")

                # Wait and check if image count stabilizes (e.g. album still loading)
                prev_count = -1
                for _ in range(4):
                    time.sleep(1.5)
                    chk_row = find_row_by_id(driver, rid)
                    cur_count = len(get_media_images_in_row(chk_row)) if chk_row else 0
                    if cur_count > 0 and cur_count == prev_count:
                        break
                    prev_count = cur_count

                saved_files = []

                # --- CASE 1: SINGLE IMAGE OR ALBUM OF IMAGES ---
                if has_img and not has_pdf:
                    fresh_row = find_row_by_id(driver, rid)
                    if fresh_row:
                        imgs = get_media_images_in_row(fresh_row)
                        plus_count = get_album_plus_count(fresh_row)
                        base_ts = int(time.time())

                        if len(imgs) > 1 or plus_count > 0:
                            print(f"[INFO] Album detected ({len(imgs)} visible tiles, +{plus_count} extra). Capturing full album...")
                            saved_files = collect_album_images_via_lightbox(
                                driver, fresh_row, saved_blob_srcs, base_ts
                            )

                        # Fallback / direct save for single image or any unsaved tile
                        fresh_row = find_row_by_id(driver, rid)
                        if fresh_row:
                            imgs = get_media_images_in_row(fresh_row)
                            for idx, img in enumerate(imgs, start=1):
                                try:
                                    src = img.get_attribute("src")
                                    if not src or src in saved_blob_srcs:
                                        continue
                                    filename = f"{base_ts}_{len(saved_files) + idx}_image.jpg"
                                    full_path = os.path.join(DOWNLOAD_FOLDER, filename)
                                    if save_blob_image(driver, img, full_path) and os.path.getsize(full_path) > 0:
                                        saved_files.append(filename)
                                        saved_blob_srcs.add(src)
                                        print(f"[SAVED] Verified on disk: {filename}")
                                except Exception as img_err:
                                    print(f"[ERROR] Failed saving image #{idx}: {img_err}")

                # --- CASE 2: PDF ---
                elif has_pdf:
                    before_files = set(os.listdir(DOWNLOAD_FOLDER))
                    pdf_file = download_pdf_safely(driver, rid, before_files)
                    if pdf_file:
                        saved_files.append(pdf_file)
                        print(f"[SAVED] Verified on disk: {pdf_file}")

                # --- VERIFY & REPLY ---
                if saved_files:
                    time.sleep(3)
                    if reply_with_retry_and_refresh(driver, rid, "تم الارشفة", max_attempts=3):
                        print(f"[REPLIED] Quoted message & sent: تم الارشفة (for {len(saved_files)} file(s))")
                    else:
                        print("[WARN] Saved file(s), but could not send quoted reply even after retry & refresh.")
                else:
                    print(f"[FAILED] Could not verify {item_type} download. Skipping reply.")

                fresh_row = find_row_by_id(driver, rid)
                if fresh_row:
                    for r_id in get_row_ids(fresh_row):
                        processed_ids.add(r_id)
                processed_ids.add(rid)
                time.sleep(3)

        except Exception as e:
            print(f"[ERROR] Loop exception: {e}")
            time.sleep(3)

        time.sleep(2)


# =====================================================================
# DESKTOP GUI WRAPPER
# Everything below only *connects* the untouched core code above to a UI:
#   - print()/stderr  -> on-screen console
#   - DOWNLOAD_FOLDER -> Save Folder selector (settings.json)
#   - "[SAVED] ..." log lines -> live counters + saved-files list
#   - run_bot()       -> background daemon thread with a threading.Event stop flag
# =====================================================================
APP_TITLE = "WhatsApp Archiver"
FOOTER_TEXT = "Copyright © Mostafa Adel"
SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
DEFAULT_SAVE_DIR = DOWNLOAD_FOLDER
DEFAULT_GEOMETRY = "1000x820"
IMAGE_EXTS = (".png", ".jpg", ".jpeg")
LIST_EXTS = IMAGE_EXTS + (".pdf",)
MAX_CONSOLE_LINES = 5000
SAVED_LINE_RE = re.compile(r"^\s*\[SAVED\].*?Verified on disk:\s*(.+?)\s*$")


# ---------------------------------------------------------------------
# settings.json (silent auto-save, safe fallback to defaults)
# ---------------------------------------------------------------------
def _default_settings():
    return {
        "save_dir": DEFAULT_SAVE_DIR,
        "auto_start": False,
        "minimize_to_tray_on_close": True,
        "geometry": "",
        "lifetime": {"total": 0, "images": 0, "pdfs": 0},
    }


def _valid_geometry(geo):
    if not isinstance(geo, str):
        return False
    if not re.match(r"^\d+x\d+([+-]-?\d+){2}$", geo):
        return False
    w, h, x, y = (int(n) for n in re.findall(r"-?\d+", geo))
    return w >= 600 and h >= 500 and abs(x) <= 8000 and abs(y) <= 8000


def load_settings():
    """Return (settings, notice). Any problem falls back to clean defaults."""
    settings = _default_settings()
    notice = None
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("settings root is not a JSON object")

        if isinstance(data.get("save_dir"), str) and data["save_dir"].strip():
            settings["save_dir"] = os.path.normpath(data["save_dir"].strip())
        if isinstance(data.get("auto_start"), bool):
            settings["auto_start"] = data["auto_start"]
        if isinstance(data.get("minimize_to_tray_on_close"), bool):
            settings["minimize_to_tray_on_close"] = data["minimize_to_tray_on_close"]
        if _valid_geometry(data.get("geometry")):
            settings["geometry"] = data["geometry"]
        life = data.get("lifetime")
        if isinstance(life, dict):
            for key in ("total", "images", "pdfs"):
                val = life.get(key)
                if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                    settings["lifetime"][key] = val
    except FileNotFoundError:
        pass  # first launch: defaults are used and the file is created on the first change
    except Exception as e:
        settings = _default_settings()
        notice = f"[GUI][WARN] settings.json is corrupted ({e}). Using clean defaults."
    return settings, notice


_settings_warned = False


def save_settings(settings):
    """Atomically write settings.json. Never raises."""
    global _settings_warned
    tmp_path = SETTINGS_PATH + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, SETTINGS_PATH)
        return True
    except Exception as e:
        if not _settings_warned:
            _settings_warned = True
            print(f"[GUI][WARN] Could not write settings.json: {e}")
        return False


# ---------------------------------------------------------------------
# print() -> UI console redirection
# ---------------------------------------------------------------------
class _ConsoleStream:
    """File-like object that forwards everything written to it to the UI thread via a queue."""

    encoding = "utf-8"

    def __init__(self, ui_queue):
        self._queue = ui_queue
        self._buffer = ""
        self._lock = threading.Lock()

    def write(self, text):
        if not text:
            return 0
        if not isinstance(text, str):
            text = str(text)
        self._queue.put(("log", text))
        with self._lock:
            self._buffer += text
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                match = SAVED_LINE_RE.match(line)
                if match:
                    self._queue.put(("saved", match.group(1)))
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False


# ---------------------------------------------------------------------
# Background thread plumbing (core run_bot() stays untouched)
# ---------------------------------------------------------------------
class _StopBot(BaseException):
    """Raised inside the bot thread to leave run_bot() cleanly.
    Derives from BaseException so the core's `except Exception` blocks cannot swallow it."""


_bot_state = {"thread": None, "driver": None, "stop_event": None}
_real_sleep = time.sleep
_real_firefox = webdriver.Firefox


def _stoppable_sleep(seconds):
    """time.sleep replacement: in the bot thread it wakes up quickly when the stop flag is set."""
    if threading.current_thread() is not _bot_state.get("thread"):
        return _real_sleep(seconds)
    stop_event = _bot_state.get("stop_event")
    remaining = float(seconds)
    while remaining > 0:
        if stop_event is not None and stop_event.is_set():
            raise _StopBot()
        step = min(0.2, remaining)
        _real_sleep(step)
        remaining -= step
    if stop_event is not None and stop_event.is_set():
        raise _StopBot()


def _tracked_firefox(*args, **kwargs):
    """Same as webdriver.Firefox, but remembers the driver so the GUI can close the browser on Stop."""
    drv = _real_firefox(*args, **kwargs)
    _bot_state["driver"] = drv
    return drv


def _install_hooks():
    time.sleep = _stoppable_sleep
    webdriver.Firefox = _tracked_firefox


def _quit_driver():
    drv = _bot_state.get("driver")
    _bot_state["driver"] = None
    if drv is not None:
        try:
            drv.quit()
            print("[GUI] Browser closed.")
        except Exception:
            pass


def _bot_worker(ui_queue):
    try:
        run_bot()
    except _StopBot:
        _bot_state["thread"] = None  # no more interruptions while cleaning up
        print("[GUI] Stop requested. Script stopped.")
    except Exception as e:
        print(f"[GUI][ERROR] Script terminated unexpectedly: {e}")
    finally:
        _bot_state["thread"] = None
        _quit_driver()
        ui_queue.put(("stopped", None))


# ---------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------
def _fmt_size(num):
    num = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024


def _open_path(path):
    """Open a file/folder with the default viewer (Windows: os.startfile)."""
    try:
        if not os.path.exists(path):
            print(f"[GUI][WARN] Path does not exist: {path}")
            return
        if hasattr(os, "startfile"):
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception as e:
        print(f"[GUI][ERROR] Could not open '{path}': {e}")


def _make_tray_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(37, 211, 102, 255))
    d.rectangle((20, 14, 44, 50), fill=(255, 255, 255, 255))
    d.polygon([(34, 14), (44, 24), (34, 24)], fill=(205, 205, 205, 255))
    for y in (31, 37, 43):
        d.line((25, y, 39, y), fill=(37, 211, 102, 255), width=2)
    return img


# ---------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------
class ArchiverApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.minsize(860, 640)

        self.ui_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.bot_thread = None
        self.tray = None
        self._closing = False
        self._stopping = False
        self._geo_job = None
        self._file_paths = {}
        self._files_signature = None
        self.session = {"total": 0, "images": 0, "pdfs": 0}

        # Redirect print()/errors to the on-screen console as early as possible
        self._orig_stdout, self._orig_stderr = sys.stdout, sys.stderr
        self._stream = _ConsoleStream(self.ui_queue)
        sys.stdout = self._stream
        sys.stderr = self._stream

        self.settings, notice = load_settings()
        if not self._ensure_dir(self.settings["save_dir"]):
            print(f"[GUI][WARN] Save folder is not usable: {self.settings['save_dir']}. Using default folder.")
            self.settings["save_dir"] = DEFAULT_SAVE_DIR
            self._ensure_dir(DEFAULT_SAVE_DIR)
        self._apply_save_dir_to_core()

        self.geometry(self.settings["geometry"] or DEFAULT_GEOMETRY)
        self._build_ui()

        self.protocol("WM_DELETE_WINDOW", self._on_close_clicked)
        self.bind("<Configure>", self._on_configure)
        self.after(300, self._set_window_icon)

        if notice:
            print(notice)
        print("=======================================================")
        print(f"[GUI] {APP_TITLE} is ready.")
        print(f"[GUI] Save folder: {self.settings['save_dir']}")
        print("=======================================================")

        self._update_counter_labels()
        self.refresh_files(force=True)
        self.after(100, self._poll_queue)
        self.after(4000, self._periodic_refresh)

        if self.settings["auto_start"]:
            print("[GUI] Auto-Start is enabled. Starting the script...")
            self.after(700, self.start_bot)

    # ------------------------------ UI ------------------------------
    def _build_ui(self):
        pad = 12
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=3)
        self.grid_rowconfigure(5, weight=2)

        # Row 0: control buttons
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=pad, pady=(pad, 4))
        self.btn_start = ctk.CTkButton(
            bar, text="Start", width=110, fg_color="#2e8b57", hover_color="#256f46", command=self.toggle_bot
        )
        self.btn_start.pack(side="left")
        ctk.CTkButton(
            bar, text="Clear Console", width=120, fg_color="#4a4a4a", hover_color="#5a5a5a", command=self.clear_console
        ).pack(side="left", padx=(8, 0))
        ctk.CTkButton(
            bar, text="Minimize to Tray", width=140, fg_color="#4a4a4a", hover_color="#5a5a5a", command=self.hide_to_tray
        ).pack(side="right")

        # Row 1: status + counters
        stat = ctk.CTkFrame(self)
        stat.grid(row=1, column=0, sticky="ew", padx=pad, pady=4)
        stat.grid_columnconfigure(1, weight=1)
        self.lbl_status = ctk.CTkLabel(
            stat, text="● Stopped", text_color="#e74c3c", width=120, anchor="w",
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.lbl_status.grid(row=0, column=0, padx=(12, 6), pady=(8, 2), sticky="w")
        self.lbl_session = ctk.CTkLabel(stat, text="", anchor="w", font=ctk.CTkFont(family="Consolas", size=13))
        self.lbl_session.grid(row=0, column=1, padx=6, pady=(8, 2), sticky="w")
        ctk.CTkButton(
            stat, text="Reset", width=56, height=24, fg_color="#4a4a4a", hover_color="#5a5a5a",
            command=self.reset_session_counter,
        ).grid(row=0, column=2, padx=(6, 12), pady=(8, 2))
        self.lbl_lifetime = ctk.CTkLabel(
            stat, text="", anchor="w", text_color="#9a9a9a", font=ctk.CTkFont(family="Consolas", size=12)
        )
        self.lbl_lifetime.grid(row=1, column=1, padx=6, pady=(0, 8), sticky="w")
        ctk.CTkButton(
            stat, text="Reset", width=56, height=24, fg_color="#4a4a4a", hover_color="#5a5a5a",
            command=self.reset_lifetime_counter,
        ).grid(row=1, column=2, padx=(6, 12), pady=(0, 8))

        # Row 2: save folder
        folder = ctk.CTkFrame(self, fg_color="transparent")
        folder.grid(row=2, column=0, sticky="ew", padx=pad, pady=4)
        folder.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(folder, text="Save Folder:").grid(row=0, column=0, padx=(0, 8))
        self.var_dir = tk.StringVar(self, value=self.settings["save_dir"])
        self.entry_dir = ctk.CTkEntry(folder, textvariable=self.var_dir)
        self.entry_dir.grid(row=0, column=1, sticky="ew")
        try:
            self.entry_dir.configure(state="readonly")
        except Exception:
            self.entry_dir.configure(state="disabled")
        ctk.CTkButton(folder, text="Browse", width=80, command=self.browse_folder).grid(row=0, column=2, padx=(8, 0))
        ctk.CTkButton(folder, text="Open Folder", width=100, command=self.open_folder).grid(row=0, column=3, padx=(8, 0))

        # Row 3: options (auto-saved immediately)
        opts = ctk.CTkFrame(self, fg_color="transparent")
        opts.grid(row=3, column=0, sticky="ew", padx=pad, pady=4)
        self.var_auto = tk.BooleanVar(self, value=self.settings["auto_start"])
        self.var_tray = tk.BooleanVar(self, value=self.settings["minimize_to_tray_on_close"])
        ctk.CTkCheckBox(
            opts, text="Auto-Start on Launch", variable=self.var_auto, command=self._on_option_changed
        ).pack(side="left")
        ctk.CTkCheckBox(
            opts, text="Minimize to Tray on Close (X)", variable=self.var_tray, command=self._on_option_changed
        ).pack(side="left", padx=(24, 0))

        # Row 4: console
        cframe = ctk.CTkFrame(self, fg_color="#0C0C0C", corner_radius=6)
        cframe.grid(row=4, column=0, sticky="nsew", padx=pad, pady=4)
        cframe.grid_rowconfigure(0, weight=1)
        cframe.grid_columnconfigure(0, weight=1)
        self.console = tk.Text(
            cframe, bg="#0C0C0C", fg="#00FF00", insertbackground="#00FF00", font=("Consolas", 10),
            wrap="word", borderwidth=0, highlightthickness=0, padx=8, pady=6,
            selectbackground="#1f6aa5", state="disabled",
        )
        self.console.grid(row=0, column=0, sticky="nsew", padx=(2, 0), pady=2)
        self.console.bind("<Button-1>", lambda e: self.console.focus_set())
        csb = ctk.CTkScrollbar(cframe, command=self.console.yview)
        csb.grid(row=0, column=1, sticky="ns", pady=2)
        self.console.configure(yscrollcommand=csb.set)

        # Row 5: saved files list
        files = ctk.CTkFrame(self)
        files.grid(row=5, column=0, sticky="nsew", padx=pad, pady=4)
        files.grid_rowconfigure(1, weight=1)
        files.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(files, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=2, sticky="ew", padx=8, pady=(6, 2))
        self.lbl_files = ctk.CTkLabel(head, text="Saved Files (0)", font=ctk.CTkFont(size=13, weight="bold"))
        self.lbl_files.pack(side="left")
        ctk.CTkButton(head, text="Open File", width=90, command=self.open_selected_file).pack(side="right")
        ctk.CTkButton(
            head, text="Refresh", width=80, fg_color="#4a4a4a", hover_color="#5a5a5a",
            command=lambda: self.refresh_files(force=True),
        ).pack(side="right", padx=(0, 8))

        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Files.Treeview", background="#1b1b1b", fieldbackground="#1b1b1b", foreground="#e6e6e6",
            rowheight=24, borderwidth=0, font=("Segoe UI", 10),
        )
        style.configure(
            "Files.Treeview.Heading", background="#2b2b2b", foreground="#ffffff", relief="flat",
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Files.Treeview", background=[("selected", "#1f6aa5")], foreground=[("selected", "#ffffff")]
        )
        style.map("Files.Treeview.Heading", background=[("active", "#3a3a3a")])

        self.tree = ttk.Treeview(
            files, columns=("name", "type", "size", "modified"), show="headings",
            selectmode="browse", style="Files.Treeview",
        )
        for col, text, width, anchor, stretch in (
            ("name", "File Name", 380, "w", True),
            ("type", "Type", 70, "center", False),
            ("size", "Size", 90, "center", False),
            ("modified", "Saved At", 160, "center", False),
        ):
            self.tree.heading(col, text=text, anchor="w" if anchor == "w" else "center")
            self.tree.column(col, width=width, anchor=anchor, stretch=stretch)
        self.tree.grid(row=1, column=0, sticky="nsew", padx=(8, 0), pady=(0, 8))
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        tsb = ctk.CTkScrollbar(files, command=self.tree.yview)
        tsb.grid(row=1, column=1, sticky="ns", padx=(0, 6), pady=(0, 8))
        self.tree.configure(yscrollcommand=tsb.set)

        # Row 6: footer
        ctk.CTkLabel(
            self, text=FOOTER_TEXT, text_color="#7a7a7a", font=ctk.CTkFont(size=11)
        ).grid(row=6, column=0, pady=(2, 8))

    def _set_window_icon(self):
        try:
            self._icon_photo = ImageTk.PhotoImage(_make_tray_image())
            self.iconphoto(False, self._icon_photo)
        except Exception:
            pass

    # ------------------------- settings events -------------------------
    def _ensure_dir(self, path):
        try:
            os.makedirs(path, exist_ok=True)
            return os.path.isdir(path)
        except Exception:
            return False

    def _apply_save_dir_to_core(self):
        """Point the untouched core code at the selected save folder."""
        global DOWNLOAD_FOLDER
        DOWNLOAD_FOLDER = self.settings["save_dir"]
        try:
            options.set_preference("browser.download.dir", DOWNLOAD_FOLDER)
        except Exception as e:
            print(f"[GUI][WARN] Could not update browser download folder preference: {e}")

    def _on_option_changed(self):
        self.settings["auto_start"] = bool(self.var_auto.get())
        self.settings["minimize_to_tray_on_close"] = bool(self.var_tray.get())
        save_settings(self.settings)

    def _on_configure(self, event):
        if event.widget is not self:
            return
        if self._geo_job is not None:
            try:
                self.after_cancel(self._geo_job)
            except Exception:
                pass
        self._geo_job = self.after(600, self._flush_geometry)

    def _flush_geometry(self):
        self._geo_job = None
        try:
            if self.state() == "normal":
                geo = self.geometry()
                if _valid_geometry(geo) and geo != self.settings["geometry"]:
                    self.settings["geometry"] = geo
                    save_settings(self.settings)
        except Exception:
            pass

    # --------------------------- folder actions ---------------------------
    def browse_folder(self):
        chosen = filedialog.askdirectory(
            initialdir=self.settings["save_dir"], title="Select Save Folder", parent=self
        )
        if not chosen:
            return
        chosen = os.path.normpath(chosen)
        if not self._ensure_dir(chosen):
            print(f"[GUI][ERROR] Cannot use this folder: {chosen}")
            return
        self.settings["save_dir"] = chosen
        self.var_dir.set(chosen)
        save_settings(self.settings)
        self._apply_save_dir_to_core()
        print(f"[GUI] Save folder changed to: {chosen}")
        if self._bot_is_running():
            print("[GUI] New files go to the new folder now. Browser-level fallback downloads switch on the next Start.")
        self.refresh_files(force=True)

    def open_folder(self):
        self._ensure_dir(self.settings["save_dir"])
        _open_path(self.settings["save_dir"])

    # --------------------------- bot control ---------------------------
    def _bot_is_running(self):
        return self.bot_thread is not None and self.bot_thread.is_alive()

    def toggle_bot(self):
        if self._bot_is_running():
            self.stop_bot()
        else:
            self.start_bot()

    def start_bot(self):
        if self._bot_is_running() or self._stopping:
            return
        self._apply_save_dir_to_core()
        self.stop_event.clear()
        thread = threading.Thread(target=_bot_worker, args=(self.ui_queue,), daemon=True, name="WhatsAppBot")
        _bot_state["thread"] = thread
        _bot_state["stop_event"] = self.stop_event
        _bot_state["driver"] = None
        self.bot_thread = thread
        self._set_status("Running")
        print("[GUI] Starting the script...")
        thread.start()

    def stop_bot(self):
        thread = self.bot_thread
        if thread is None or not thread.is_alive() or self._stopping:
            return
        self._stopping = True
        self.stop_event.set()
        self._set_status("Stopping...")
        print("[GUI] Stopping... (the browser will close in a moment)")

        def watchdog():
            thread.join(timeout=6)
            if thread.is_alive():  # worker is stuck inside a long browser call: close the browser to unblock it
                _quit_driver()

        threading.Thread(target=watchdog, daemon=True, name="StopWatchdog").start()

    def _on_bot_stopped(self):
        self._stopping = False
        self.bot_thread = None
        if not self._closing:
            self._set_status("Stopped")

    def _set_status(self, state):
        if state == "Running":
            self.lbl_status.configure(text="● Running", text_color="#2ecc71")
            self.btn_start.configure(text="Stop", state="normal", fg_color="#c0392b", hover_color="#a93226")
        elif state == "Stopping...":
            self.lbl_status.configure(text="● Stopping...", text_color="#f39c12")
            self.btn_start.configure(text="Stopping...", state="disabled")
        else:
            self.lbl_status.configure(text="● Stopped", text_color="#e74c3c")
            self.btn_start.configure(text="Start", state="normal", fg_color="#2e8b57", hover_color="#256f46")

    # ------------------------ console + counters ------------------------
    def clear_console(self):
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")

    def _append_console(self, text):
        at_bottom = self.console.yview()[1] >= 0.999
        self.console.configure(state="normal")
        self.console.insert("end", text)
        total_lines = int(self.console.index("end-1c").split(".")[0])
        if total_lines > MAX_CONSOLE_LINES:
            self.console.delete("1.0", f"{total_lines - MAX_CONSOLE_LINES}.0")
        self.console.configure(state="disabled")
        if at_bottom:
            self.console.see("end")

    @staticmethod
    def _counter_text(c):
        return f"Total: {c['total']} | Images: {c['images']} | PDFs: {c['pdfs']}"

    def _update_counter_labels(self):
        self.lbl_session.configure(text=self._counter_text(self.session))
        self.lbl_lifetime.configure(text="All-time  " + self._counter_text(self.settings["lifetime"]))

    def reset_session_counter(self):
        self.session = {"total": 0, "images": 0, "pdfs": 0}
        self._update_counter_labels()

    def reset_lifetime_counter(self):
        self.settings["lifetime"] = {"total": 0, "images": 0, "pdfs": 0}
        save_settings(self.settings)
        self._update_counter_labels()

    def _on_file_saved(self, filename):
        low = filename.lower()
        for counter in (self.session, self.settings["lifetime"]):
            counter["total"] += 1
            if low.endswith(".pdf"):
                counter["pdfs"] += 1
            elif low.endswith(IMAGE_EXTS + (".webp",)):
                counter["images"] += 1
        self._update_counter_labels()
        save_settings(self.settings)
        self.after(400, self.refresh_files)

    # ------------------------- queue from threads -------------------------
    def _poll_queue(self):
        if self._closing:
            return
        chunks = []
        try:
            for _ in range(2000):
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    chunks.append(payload)
                elif kind == "saved":
                    self._on_file_saved(payload)
                elif kind == "stopped":
                    self._on_bot_stopped()
                elif kind == "tray_show":
                    self.show_window()
                elif kind == "tray_exit":
                    if chunks:
                        self._append_console("".join(chunks))
                        chunks = []
                    self.exit_app()
                    return
        except queue.Empty:
            pass
        if chunks:
            self._append_console("".join(chunks))
        self.after(100, self._poll_queue)

    # --------------------------- saved files list ---------------------------
    def _selected_path(self):
        sel = self.tree.selection()
        return self._file_paths.get(sel[0]) if sel else None

    def refresh_files(self, force=False):
        folder = self.settings["save_dir"]
        entries = []
        try:
            with os.scandir(folder) as it:
                for entry in it:
                    if entry.is_file() and entry.name.lower().endswith(LIST_EXTS):
                        st = entry.stat()
                        entries.append((entry.name, entry.path, st.st_mtime, st.st_size))
        except Exception:
            entries = []
        entries.sort(key=lambda e: e[2], reverse=True)  # newest first

        signature = (folder, tuple((n, m, s) for n, _, m, s in entries))
        if not force and signature == self._files_signature:
            return
        self._files_signature = signature

        selected = self._selected_path()
        self.tree.delete(*self.tree.get_children())
        self._file_paths = {}
        for idx, (name, path, mtime, size) in enumerate(entries):
            iid = str(idx)
            self._file_paths[iid] = path
            ftype = "PDF" if name.lower().endswith(".pdf") else "Image"
            self.tree.insert(
                "", "end", iid=iid,
                values=(name, ftype, _fmt_size(size), datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")),
            )
            if path == selected:
                self.tree.selection_set(iid)
        self.lbl_files.configure(text=f"Saved Files ({len(entries)})")

    def _periodic_refresh(self):
        if self._closing:
            return
        self.refresh_files()
        self.after(4000, self._periodic_refresh)

    def _on_tree_double_click(self, event):
        row = self.tree.identify_row(event.y)
        if not row:
            return
        self.tree.selection_set(row)
        self.open_selected_file()

    def open_selected_file(self):
        path = self._selected_path()
        if not path:
            print("[GUI] Select a file in the list first.")
            return
        _open_path(path)  # opened only by the user, never by the script

    # ------------------------------ tray ------------------------------
    def hide_to_tray(self):
        if self.tray is None:
            try:
                menu = pystray.Menu(
                    pystray.MenuItem("Show Window", self._tray_show_cb, default=True),
                    pystray.MenuItem("Exit App", self._tray_exit_cb),
                )
                self.tray = pystray.Icon("WhatsAppArchiver", _make_tray_image(), APP_TITLE, menu)
                self.tray.run_detached()
            except Exception as e:
                self.tray = None
                print(f"[GUI][ERROR] Could not create the system tray icon: {e}")
                return
        self._flush_geometry()
        self.withdraw()
        print("[GUI] Window hidden to the system tray. The script keeps running in the background.")

    def _tray_show_cb(self, icon=None, item=None):
        self.ui_queue.put(("tray_show", None))

    def _tray_exit_cb(self, icon=None, item=None):
        self.ui_queue.put(("tray_exit", None))

    def _stop_tray_icon(self):
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None

    def show_window(self):
        self._stop_tray_icon()
        self.deiconify()
        self.lift()
        self.focus_force()

    # ------------------------------ closing ------------------------------
    def _on_close_clicked(self):
        if self.settings["minimize_to_tray_on_close"]:
            self.hide_to_tray()
        else:
            self.exit_app()

    def exit_app(self):
        if self._closing:
            return
        self._closing = True
        self._flush_geometry()
        self.withdraw()
        try:
            if self._geo_job is not None:
                self.after_cancel(self._geo_job)
        except Exception:
            pass

        thread = self.bot_thread
        if thread is not None and thread.is_alive():
            self.stop_event.set()
            thread.join(timeout=8)
            if thread.is_alive():
                _quit_driver()
                thread.join(timeout=3)

        save_settings(self.settings)
        self._stop_tray_icon()
        sys.stdout, sys.stderr = self._orig_stdout, self._orig_stderr
        self.destroy()


def main():
    _install_hooks()
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    app = ArchiverApp()
    app.mainloop()


if __name__ == "__main__":
    main()
