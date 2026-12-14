import io
import tempfile
import unittest
from pathlib import Path

from workbench import pet_maker

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def sheet(color=(255, 0, 255), size=pet_maker.SIZE, dot=True):
    image = Image.new("RGB", size, color)
    if dot:
        for x in range(100, 160):
            for y in range(100, 160):
                image.putpixel((x, y), (30, 120, 40))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class PromptTests(unittest.TestCase):
    def test_needs_description_or_photo(self):
        with self.assertRaises(pet_maker.PetError):
            pet_maker.build_prompt("")
        self.assertIn("foto adjunta", pet_maker.build_prompt("", has_photo=True))

    def test_prompt_states_grid_and_background(self):
        text = pet_maker.build_prompt("un gato naranja", name="Michi")
        for part in ("6 columnas por 4 filas", "#FF00FF", "gato naranja", "Michi", "APARECIENDO", "EN ESPERA"):
            self.assertIn(part, text)

    def test_slug(self):
        self.assertEqual(pet_maker.slug("Ñandú Ágil!"), "nandu-agil")  # La Ñ queda como n, como cualquier acento.
        self.assertEqual(pet_maker.slug("???"), "mascota")


@unittest.skipIf(Image is None, "falta Pillow")
class SheetTests(unittest.TestCase):
    def test_magenta_becomes_transparent(self):
        png = pet_maker.process(sheet())
        image = Image.open(io.BytesIO(png)).convert("RGBA")
        self.assertEqual(image.size, pet_maker.SIZE)
        self.assertEqual(image.getpixel((5, 5))[3], 0)
        self.assertEqual(image.getpixel((120, 120))[3], 255)

    def test_rejects_wrong_shape_and_missing_background(self):
        with self.assertRaises(pet_maker.PetError):
            pet_maker.process(sheet(size=(1000, 1000)))
        with self.assertRaises(pet_maker.PetError):
            pet_maker.process(sheet(color=(240, 240, 240)))
        with self.assertRaises(pet_maker.PetError):
            pet_maker.process(b"no es una imagen")

    def test_save_and_list_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            first = pet_maker.save_sheet(folder, "Michi", sheet(), description="gato")
            second = pet_maker.save_sheet(folder, "Michi", sheet())
            self.assertEqual((first["id"], second["id"]), ("michi", "michi-2"))
            self.assertTrue((Path(folder) / "michi" / "sheet.png").is_file())
            self.assertEqual([item["id"] for item in pet_maker.list_pets(folder)], ["michi", "michi-2"])


if __name__ == "__main__":
    unittest.main()
