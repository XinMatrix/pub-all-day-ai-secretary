"""S10 optional OCR tests: Windows built-in OCR for images and scanned PDFs.

Skipped automatically when the Windows OCR helper or a needed language pack is
not available on this machine.
"""

import tempfile
import unittest
from pathlib import Path

import win_ocr
from pdf_to_documents import convert, convert_image

HAS_OCR = win_ocr.available()


def _make_text_image(path, text, size=(1400, 500), font_px=64):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", font_px)
    draw.text((60, 90), text, fill="black", font=font)
    img.save(path)
    return path


class WinOcrImageTest(unittest.TestCase):
    @unittest.skipUnless(HAS_OCR, "Windows OCR helper not available")
    def test_ocr_chinese_image_and_convert(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        image = _make_text_image(root / "note.png", "发票金额三百元，请财务部归档。")
        pages = win_ocr.ocr_image(image)
        self.assertEqual(pages[0]["page"], 1)
        self.assertIn("三百元", pages[0]["text"])
        self.assertIn("财务部", pages[0]["text"])
        # CJK inter-character spaces from Windows OCR are normalized away.
        self.assertNotIn("发 票", pages[0]["text"])
        info = convert_image(image, "owner-a", root / "documents", doc_id="note", title="报销说明")
        self.assertTrue(info["written"])
        data = (root / "documents" / "owner-a" / "note.json").read_text(encoding="utf-8")
        self.assertIn("三百元", data)
        self.assertIn("报销说明", data)

    @unittest.skipUnless(HAS_OCR, "Windows OCR helper not available")
    def test_ocr_scanned_pdf_pages_via_convert(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not available")
        img = Image.new("RGB", (1400, 500), "white")
        from PIL import ImageDraw, ImageFont

        draw = ImageDraw.Draw(img)
        draw.text((60, 90), "样品发票合计三百元。", fill="black",
                  font=ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 64))
        scanned = root / "scan.pdf"
        img.save(scanned, "PDF")
        # No extractable text: OCR is required.
        info_text_only = convert(scanned, "owner-a", root / "documents", doc_id="scan")
        self.assertFalse(info_text_only["written"])
        info = convert(scanned, "owner-a", root / "documents", doc_id="scan", title="扫描发票", ocr=True)
        self.assertTrue(info["written"], info)
        self.assertGreaterEqual(info.get("ocr_pages", 0), 1)
        pages = (root / "documents" / "owner-a" / "scan.json").read_text(encoding="utf-8")
        self.assertIn("三百元", pages)


if __name__ == "__main__":
    unittest.main()
