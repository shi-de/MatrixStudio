"""Evidence-based capability report for the inspected KK_OLED snapshot."""

VERSION = "f01831d63b1d426b629921edaba644732aa29223"


def capability() -> dict:
    """No standalone KK_OLED font generator is shipped or invoked here.

    The inspected decoder accepts u8g2 compressed data. Applications may use
    export_u8g2 with their explicit local converter, then link the constant
    array and pass it to OLED_SetFont. This is tested separately from claiming
    a dedicated three-argument KK_OLED exporter.
    """
    return {
        "adapter": "kk_oled",
        "supported": False,
        "version": VERSION,
        "reason": "No standalone offline KK_OLED encoder is implemented. The upstream "
                  "kk-oled-font workflow generates fonts through an online API, which "
                  "this adapter never calls. The inspected runtime reads u8g2 -f 1 "
                  "compressed fonts; explicit local export_u8g2 is available separately.",
        "compatible_format": "u8g2 compressed font (bdfconv -f 1)",
        "evidence": [
            "skills/kk-oled-port/assets/kk-oled-runtime/include/kk_oled.h:183",
            "skills/kk-oled-port/assets/kk-oled-runtime/graphics/kk_oled_font.c:8-33",
            "skills/kk-oled-port/assets/kk-oled-runtime/graphics/kk_oled_font.c:136-164",
            "skills/kk-oled-port/assets/kk-oled-runtime/graphics/kk_oled_font.c:189-255",
            "skills/kk-oled-port/assets/kk-oled-runtime/graphics/kk_oled_font.c:327-382",
            "skills/kk-oled-font/SKILL.md:13-15",
        ],
        "network_used": False,
    }
