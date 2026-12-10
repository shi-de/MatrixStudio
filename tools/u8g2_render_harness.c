/* Host-only adapter verification: actual upstream decoder and buffer writes.
 * No display hardware, private font decoder, or replacement line renderer.
 * Font is compiled separately as fontstudio_test_font. Arguments are decimal
 * codepoints drawn at baseline (12,20), with each advance moving the pen.
 * Output: total advance, then 1024 page-buffer bytes as hexadecimal.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "u8g2.h"
/* Publicly linked upstream implementation, declared locally as in u8g2_setup.c. */
extern void u8g2_draw_hv_line_2dir(u8g2_t *, u8g2_uint_t, u8g2_uint_t, u8g2_uint_t, uint8_t);

extern const uint8_t fontstudio_test_font[];
static uint8_t buffer[128 * 64 / 8];

int main(int argc, char **argv)
{
    u8g2_t u;
    u8x8_display_info_t display;
    const u8g2_cb_t callbacks = {NULL, NULL, u8g2_draw_hv_line_2dir};
    int pen = 12;
    int i;
    memset(&u, 0, sizeof(u));
    memset(&display, 0, sizeof(display));
    display.tile_width = 16;
    display.tile_height = 8;
    display.pixel_width = 128;
    display.pixel_height = 64;
    u.u8x8.display_info = &display;
    u.cb = &callbacks;
    u.ll_hvline = u8g2_ll_hvline_vertical_top_lsb;
    u.tile_buf_ptr = buffer;
    u.tile_buf_height = 8;
    u.pixel_buf_width = u.width = 128;
    u.pixel_buf_height = u.height = 64;
    u.buf_y1 = 64;
    u.user_x1 = 128;
    u.user_y1 = 64;
#ifdef U8G2_WITH_CLIP_WINDOW_SUPPORT
    u.clip_x1 = 128;
    u.clip_y1 = 64;
    u.is_page_clip_window_intersection = 1;
#endif
    u.draw_color = 1;
    u8g2_SetFont(&u, fontstudio_test_font);
    u8g2_SetFontPosBaseline(&u);
    u8g2_SetFontMode(&u, 1);
    for (i = 1; i < argc; ++i) {
        unsigned long cp = strtoul(argv[i], NULL, 10);
        pen += u8g2_DrawGlyph(&u, (u8g2_uint_t)pen, 20, (uint16_t)cp);
    }
    printf("%d\n", pen - 12);
    for (i = 0; i < (int)sizeof(buffer); ++i)
        printf("%02x", buffer[i]);
    putchar('\n');
    return 0;
}
