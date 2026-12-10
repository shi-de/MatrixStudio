"""Software-only display refresh abstractions backed by inspected u8g2 behavior."""

from dataclasses import dataclass
from copy import deepcopy


_TILE_CONTROLLERS = frozenset({'ssd1306'})


@dataclass(frozen=True)
class OledRefreshConfig:
    buffer_mode: str = 'full'  # full / page
    api: str = 'u8g2'  # u8g2 / u8x8
    controller: str = ''
    tile_area: tuple[int, int, int, int] | None = None  # tx, ty, tw, th; 8x8 tile units

    @property
    def tile_area_allowed(self):
        return (self.buffer_mode == 'full' and self.api == 'u8x8'
                and self.controller.lower() in _TILE_CONTROLLERS
                and self.tile_area is not None)


def normalize_oled_config(values):
    values = values or {}
    area = values.get('tile_area')
    if area is not None:
        area = tuple(area)
    return OledRefreshConfig(
        buffer_mode=values.get('buffer_mode', 'full'),
        api=values.get('api', 'u8g2'),
        controller=values.get('controller', ''),
        tile_area=area,
    )


def oled_refresh_steps(pixels, config):
    """Return abstract draw/commit steps; never models bus bytes or timing."""
    config = normalize_oled_config(config) if not isinstance(config, OledRefreshConfig) else config
    height = len(pixels)
    width = len(pixels[0]) if height else 0
    if config.buffer_mode not in ('full', 'page'):
        raise ValueError('buffer_mode must be full or page')
    if config.api not in ('u8g2', 'u8x8'):
        raise ValueError('api must be u8g2 or u8x8')
    if config.tile_area_allowed:
        tx, ty, tw, th = config.tile_area
        if min(tx, ty, tw, th) < 0 or not tw or not th:
            raise ValueError('tile_area must contain positive tile dimensions')
        if tx + tw > (width + 7) // 8 or ty + th > (height + 7) // 8:
            raise ValueError('tile_area exceeds the screen tile bounds')
        return [{'kind': 'draw_tile_area', 'tile_area': config.tile_area,
                 'rotation': 'ignored', 'pixels': deepcopy(pixels),
                 'note': '8x8 tile coordinates; no e-paper refresh'}]
    if config.buffer_mode == 'full':
        return [{'kind': 'draw_full_buffer', 'region': (0, 0, width, height),
                 'pixels': deepcopy(pixels)},
                {'kind': 'commit_full_buffer', 'region': (0, 0, width, height),
                 'note': 'software commit abstraction'}]
    steps = []
    for page_y in range(0, height, 8):
        region = (0, page_y, width, min(8, height - page_y))
        steps.append({'kind': 'draw_page', 'region': region,
                      'pixels': deepcopy(pixels[page_y:page_y + 8])})
        steps.append({'kind': 'commit_page', 'region': region,
                      'note': 'software page commit abstraction'})
    return steps
