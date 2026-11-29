import unittest

from i3_kitty_dropdown.core import (
    border_spec,
    clamp_percent,
    compute_geometry,
    find_window_in_tree,
    has_terminal,
    normalize_position,
    quote_i3,
    window_matches,
)


class ClampPercentTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(clamp_percent("85"), 85)
        self.assertEqual(clamp_percent(70), 70)

    def test_bounds(self):
        self.assertEqual(clamp_percent("120"), 100)
        self.assertEqual(clamp_percent("2"), 10)

    def test_invalid_values_use_default(self):
        self.assertEqual(clamp_percent(None), 85)
        self.assertEqual(clamp_percent("wide"), 85)


class NormalizePositionTests(unittest.TestCase):
    def test_known_positions(self):
        self.assertEqual(normalize_position("top"), "top")
        self.assertEqual(normalize_position("BOTTOM"), "bottom")
        self.assertEqual(normalize_position(" bottom "), "bottom")

    def test_invalid_uses_default(self):
        self.assertEqual(normalize_position(None), "top")
        self.assertEqual(normalize_position("left"), "top")


class HasTerminalTests(unittest.TestCase):
    def test_non_list_is_false(self):
        self.assertFalse(has_terminal(None))
        self.assertFalse(has_terminal({}))

    def test_empty_windows_is_false(self):
        self.assertFalse(has_terminal([]))
        self.assertFalse(has_terminal([{"tabs": []}]))
        self.assertFalse(has_terminal([{"tabs": [{"windows": []}]}]))

    def test_a_terminal_window_is_true(self):
        data = [
            {
                "id": 1,
                "tabs": [
                    {"windows": [{"id": 1, "title": "~"}]},
                ],
            }
        ]
        self.assertTrue(has_terminal(data))

    def test_ignores_malformed_entries(self):
        self.assertFalse(has_terminal(["not a window"]))
        self.assertTrue(
            has_terminal(
                [
                    "not a window",
                    {"tabs": ["nope", {"windows": [{"id": 2}]}]},
                ]
            )
        )


class ComputeGeometryTests(unittest.TestCase):
    RECT = {"x": 0, "y": 0, "width": 1920, "height": 1080}

    def test_top(self):
        self.assertEqual(
            compute_geometry(self.RECT, percent=85, position="top", margin=0),
            (0, 0, 1920, 918),
        )

    def test_bottom(self):
        self.assertEqual(
            compute_geometry(self.RECT, percent=85, position="bottom", margin=0),
            (0, 162, 1920, 918),
        )

    def test_margin_on_all_sides(self):
        self.assertEqual(
            compute_geometry(self.RECT, percent=50, position="top", margin=10),
            (10, 10, 1900, 530),
        )

    def test_secondary_monitor_offset(self):
        rect = {"x": 1920, "y": 30, "width": 1280, "height": 1024}
        self.assertEqual(
            compute_geometry(rect, percent=50, position="top", margin=0),
            (1920, 30, 1280, 512),
        )

    def test_laptop_single_monitor_hidpi(self):
        # blackslate: 2736x1824 internal panel, 41px i3bar.
        rect = {"x": 0, "y": 0, "width": 2736, "height": 1783}
        self.assertEqual(
            compute_geometry(rect, percent=85, position="top", margin=0),
            (0, 0, 2736, 1516),
        )

    def test_degenerate_rect_has_positive_size(self):
        x, y, width, height = compute_geometry({}, percent=50)
        self.assertEqual((x, y, width, height), (0, 0, 1, 1))


def make_tree():
    window = {
        "id": 42,
        "type": "floating_con",
        "window": 1234,
        "window_properties": {"class": "kitty-dropdown", "instance": "kitty"},
        "focused": True,
    }
    workspace = {
        "id": 10,
        "type": "workspace",
        "name": "1a",
        "floating_nodes": [window],
    }
    content = {"id": 9, "type": "con", "nodes": [workspace]}
    output = {"id": 8, "type": "output", "name": "HDMI-A-1", "nodes": [content]}
    return {
        "id": 1,
        "type": "root",
        "nodes": [output],
    }


class FindWindowTests(unittest.TestCase):
    def test_finds_floating_window_and_workspace(self):
        info = find_window_in_tree(make_tree())
        self.assertIsNotNone(info)
        self.assertEqual(info["node"]["id"], 42)
        self.assertEqual(info["workspace"]["name"], "1a")
        self.assertEqual(info["output"]["name"], "HDMI-A-1")

    def test_returns_none_for_malformed_tree(self):
        self.assertIsNone(find_window_in_tree(None))
        self.assertIsNone(find_window_in_tree([]))
        self.assertIsNone(find_window_in_tree({}))

    def test_ignores_non_client_nodes(self):
        tree = make_tree()
        tree["nodes"][0]["nodes"][0]["nodes"][0]["floating_nodes"][0]["window"] = None
        self.assertIsNone(find_window_in_tree(tree))

    def test_matches_instance_and_app_id(self):
        for key, value in (
            ("window_properties", {"instance": "kitty-dropdown"}),
            ("app_id", "kitty-dropdown"),
        ):
            node = {"window": 1, key: value}
            if key == "window_properties":
                node["window_properties"] = value
            self.assertTrue(window_matches(node))

    def test_finds_focused_tiled_window(self):
        tree = {
            "id": 1,
            "type": "root",
            "nodes": [
                {
                    "id": 2,
                    "type": "output",
                    "nodes": [
                        {
                            "id": 3,
                            "type": "con",
                            "nodes": [
                                {
                                    "id": 4,
                                    "type": "workspace",
                                    "name": "2b",
                                    "nodes": [
                                        {
                                            "id": 5,
                                            "type": "con",
                                            "window": 99,
                                            "window_properties": {
                                                "class": "kitty-dropdown"
                                            },
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }
        info = find_window_in_tree(tree)
        self.assertIsNotNone(info)
        self.assertEqual(info["workspace"]["name"], "2b")
        self.assertEqual(info["node"]["window"], 99)


class QuoteTests(unittest.TestCase):
    def test_simple_name(self):
        self.assertEqual(quote_i3("1a"), '"1a"')

    def test_escapes_quotes_and_backslashes(self):
        self.assertEqual(quote_i3('a"b\\c'), '"a\\"b\\\\c"')


class BorderTests(unittest.TestCase):
    def test_pixel_border(self):
        self.assertEqual(border_spec(2), "pixel 2")

    def test_no_border(self):
        self.assertEqual(border_spec(0), "none")


if __name__ == "__main__":
    unittest.main()
