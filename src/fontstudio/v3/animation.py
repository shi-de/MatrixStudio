"""Software-only v3 animation and refresh; no hardware timing or legacy aliases."""
from __future__ import annotations

from dataclasses import dataclass


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} must be an integer in [{low}, {high}]')


@dataclass(frozen=True)
class Animation:
    type: str = 'static'
    delay_ms: int = 0
    duration_ms: int = 1000
    repeat: int = 1
    dx: int = 0
    dy: int = 0


def validate_animation(value):
    if type(value) is not Animation or value.type not in ('static', 'reveal', 'blink', 'slide'):
        raise ValueError('unsupported animation type')
    _integer(value.delay_ms, 'animation delay', 0, 0xFFFFFFFF)
    _integer(value.duration_ms, 'animation duration', 1, 65535)
    _integer(value.repeat, 'animation repeat', 1, 65535)
    _integer(value.dx, 'animation dx', -32768, 32767)
    _integer(value.dy, 'animation dy', -32768, 32767)


@dataclass(frozen=True)
class RefreshConfig:
    buffer_mode: str = 'full'
    api: str = 'u8g2'
    controller: str = ''
    tile_area: tuple[int, int, int, int] | None = None


def validate_refresh(config, width, height):
    if type(config) is not RefreshConfig or config.buffer_mode not in ('full', 'page') or config.api not in ('u8g2', 'u8x8'):
        raise ValueError('unsupported OLED software refresh mode/API')
    if type(config.controller) is not str or config.controller.lower() not in ('', 'ssd1306'):
        raise ValueError('unsupported OLED refresh controller')
    if config.tile_area is not None:
        if config.buffer_mode != 'full' or config.api != 'u8x8' or config.controller.lower() != 'ssd1306':
            raise ValueError('tile area requires full/u8x8/ssd1306')
        area = config.tile_area
        if type(area) is not tuple or len(area) != 4:
            raise ValueError('invalid tile area')
        for number, (lo, hi) in zip(area, ((0, 2047), (0, 2047), (1, 2048), (1, 2048))):
            _integer(number, 'tile coordinate', lo, hi)
        x, y, w, h = area
        if x + w > (width + 7) // 8 or y + h > (height + 7) // 8:
            raise ValueError('tile area exceeds screen')


def animation_state(animation, time_ms, origin):
    """(x, y, visible, reveal_q16, reveal numerator/denominator)."""
    validate_animation(animation)
    _integer(time_ms, 'animation time_ms', 0, 0xFFFFFFFF)
    x, y = origin
    if animation.type == 'static':
        return x, y, True, 65535, 1, 1
    if time_ms < animation.delay_ms:
        return x, y, False, 0, 0, 1
    elapsed = time_ms - animation.delay_ms
    if elapsed >= animation.duration_ms * animation.repeat:
        return x, y, True, 65535, 1, 1
    cycle = elapsed % animation.duration_ms
    if animation.type == 'reveal':
        numerator = cycle + 1
        return x, y, True, numerator * 65535 // animation.duration_ms, numerator, animation.duration_ms
    if animation.type == 'blink':
        visible = cycle < (animation.duration_ms + 1) // 2
        return x, y, visible, 65535 if visible else 0, 1, 1
    remaining = animation.duration_ms - cycle
    def shift(delta):
        return (1 if delta >= 0 else -1) * (abs(delta) * remaining // animation.duration_ms)
    return x + shift(animation.dx), y + shift(animation.dy), True, 65535, 1, 1


def frame_pixels(snapshot, events, time_ms):
    """Compose already-rendered formal parts; never rerender or modify snapshot."""
    _integer(time_ms, 'animation time_ms', 0, 0xFFFFFFFF)
    if snapshot.screen_size is None:
        raise ValueError('animation requires an active formal screen')
    width, height = snapshot.screen_size
    pixels = [bytearray(width) for _ in range(height)]
    for index, origin, animation in events:
        part = snapshot.records[index]
        x, y, visible, _, numerator, denominator = animation_state(animation, time_ms, origin)
        if not visible:
            continue
        reveal = part.width * numerator // denominator
        for py in range(max(0, -y), min(part.height, height - y)):
            row = part.pixels[py]
            for px in range(max(0, -x), min(reveal, width - x)):
                pixels[y + py][x + px] |= row[px]
    return tuple(tuple(row) for row in pixels)


def refresh_steps(pixels, config):
    """Abstract draw/commit steps, not bus transfer, timing or a device driver."""
    if not pixels or not pixels[0]:
        raise ValueError('refresh requires nonempty pixels')
    height, width = len(pixels), len(pixels[0])
    if width > 16384 or height > 16384 or width * height > 4_194_304 or any(
            len(row) != width or any(type(bit) is not int or bit not in (0, 1) for bit in row) for row in pixels):
        raise ValueError('invalid refresh pixel matrix')
    validate_refresh(config, width, height)
    immutable = tuple(tuple(row) for row in pixels)
    if config.tile_area is not None:
        tx, ty, tw, th = config.tile_area
        left, top = tx * 8, ty * 8
        region = (left, top, min(tw * 8, width - left), min(th * 8, height - top))
        return ({'kind': 'draw_tile_area', 'tile_area': config.tile_area, 'region': region,
                 'pixels': tuple(row[left:left + region[2]] for row in immutable[top:top + region[3]])},)
    if config.buffer_mode == 'full':
        region = (0, 0, width, height)
        return ({'kind': 'draw_full_buffer', 'region': region, 'pixels': immutable},
                {'kind': 'commit_full_buffer', 'region': region})
    steps = []
    for y in range(0, height, 8):
        region = (0, y, width, min(8, height-y))
        steps += [{'kind': 'draw_page', 'region': region, 'pixels': immutable[y:y+8]},
                  {'kind': 'commit_page', 'region': region}]
    return tuple(steps)
