import pytest

from fontstudio.core.display_preview import (
    OledRefreshConfig, oled_refresh_steps,
)


def test_oled_full_and_page_refresh_steps_are_abstract_buffer_operations():
    pixels = [[int(x == y) for x in range(8)] for y in range(16)]
    full = oled_refresh_steps(pixels, OledRefreshConfig(buffer_mode='full'))
    assert [step['kind'] for step in full] == ['draw_full_buffer', 'commit_full_buffer']
    assert full[1]['region'] == (0, 0, 8, 16)
    pages = oled_refresh_steps(pixels, OledRefreshConfig(buffer_mode='page'))
    assert [step['kind'] for step in pages] == [
        'draw_page', 'commit_page', 'draw_page', 'commit_page']
    assert [step['region'] for step in pages if step['kind'] == 'commit_page'] == [
        (0, 0, 8, 8), (0, 8, 8, 8)]
    assert 'software' in pages[1]['note']


def test_tile_update_requires_full_buffer_u8x8_and_confirmed_controller():
    pixels = [[0] * 128 for _ in range(64)]
    area = (1, 2, 3, 4)
    allowed = OledRefreshConfig('full', 'u8x8', 'ssd1306', area)
    steps = oled_refresh_steps(pixels, allowed)
    assert steps[0]['kind'] == 'draw_tile_area'
    assert steps[0]['tile_area'] == area and steps[0]['rotation'] == 'ignored'
    assert 'no e-paper' in steps[0]['note']
    for config in (OledRefreshConfig('page', 'u8x8', 'ssd1306', area),
                   OledRefreshConfig('full', 'u8g2', 'ssd1306', area),
                   OledRefreshConfig('full', 'u8x8', '', area)):
        assert [step['kind'] for step in oled_refresh_steps(pixels, config)] == [
            'draw_full_buffer', 'commit_full_buffer'] if config.buffer_mode == 'full' else [
                'draw_page', 'commit_page'] * 8


def test_oled_tile_area_checks_bounds_and_never_wraps():
    pixels = [[0] * 16 for _ in range(8)]
    with pytest.raises(ValueError, match='tile_area exceeds'):
        oled_refresh_steps(pixels, OledRefreshConfig('full', 'u8x8', 'ssd1306', (1, 0, 2, 1)))
