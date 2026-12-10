/* Links the unmodified upstream font decoder and pixel buffer. Hardware-only
 * interface definitions below abort if called; no glyph rendering is stubbed. */
#include <stdio.h>
#include <stdlib.h>
#include "kk_oled_internal.h"
#include "kk_oled_driver.h"
OLED_Status OLED_DriverInit(void) { abort(); }
OLED_Status OLED_DriverWriteBlocking(void) { abort(); }
OLED_Status OLED_DriverWriteIT(void) { abort(); }
OLED_Status OLED_DriverWriteDMA(void) { abort(); }
bool OLED_DriverIsBusy(void) { abort(); }
OLED_Status OLED_DriverSetContrast(uint8_t v) { (void)v; abort(); }
OLED_Status OLED_DriverSetPowerSave(bool v) { (void)v; abort(); }

extern const uint8_t fontstudio_test_font[];

int main(int argc, char **argv)
{
    int pen = 12;
    int i;
    const uint8_t *buffer;
    OLED_Clear();
    OLED_SetRotation(OLED_ROTATION_0);
    OLED_SetDrawMode(OLED_DRAW_SET);
    OLED_SetBackgroundMode(OLED_BG_TRANSPARENT);
    OLED_SetFont(fontstudio_test_font);
    OLED_SetFontPosition(OLED_FONT_POS_BASELINE);
    for (i = 1; i < argc; ++i)
        pen += OLED_DrawGlyph((int16_t)pen, 20, (uint16_t)strtoul(argv[i], NULL, 10));
    printf("%d\n", pen - 12);
    buffer = OLED_InternalTestGetDrawBuffer();
    for (i = 0; i < 1024; ++i)
        printf("%02x", buffer[i]);
    putchar('\n');
    return 0;
}
