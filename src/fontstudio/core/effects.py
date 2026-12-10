"""Deterministic output-pixel effects shared by font and image rasterization."""
from PIL import Image, ImageFilter, ImageOps


def _biased_gray(gray, weight, *, font):
    """Bias non-background coverage while preserving exact background pixels."""
    if not weight:
        return gray
    if font:
        table = [max(0, min(255, value + weight)) if value > 0 else 0 for value in range(256)]
    else:
        table = [255 - max(0, min(255, 255 - value + weight)) if value < 255 else 255
                 for value in range(256)]
    return gray.point(table)


def prepare_gray(gray, resource, *, font=False):
    """Filter grayscale before quantization; tolerance suppresses near-background.

    Font coverage is white foreground on black; image luminance is dark foreground
    on light. Smoothing is applied at output resolution, never resizes the cell.
    """
    if resource.smoothing:
        gray = gray.filter(ImageFilter.GaussianBlur(resource.smoothing))
    gray = _biased_gray(gray, resource.weight, font=font)
    if resource.tolerance:
        limit = resource.tolerance
        if font:
            gray = gray.point([0 if value <= limit else value for value in range(256)])
        else:
            gray = gray.point([255 if 255 - value <= limit else value for value in range(256)])
    return gray


def finish_pixels(pixels, resource):
    """Morphology then 8-connected speckle removal in logical foreground space."""
    if not resource.stroke and not resource.despeckle:
        return pixels
    height, width = len(pixels), len(pixels[0])
    if resource.stroke:
        mask = Image.new('L', (width, height))
        mask.putdata([255 if on else 0 for row in pixels for on in row])
        radius = abs(resource.stroke)
        # Explicit empty padding makes edge behavior independent of Pillow's
        # implicit edge replication, including when eroding a fully filled cell.
        padded = ImageOps.expand(mask, radius, fill=0)
        kernel = 2 * radius + 1
        filtered = padded.filter(ImageFilter.MaxFilter(kernel) if resource.stroke > 0
                                 else ImageFilter.MinFilter(kernel))
        values = list(filtered.crop((radius, radius, radius + width, radius + height)).getdata())
        pixels = [[int(values[y * width + x] != 0) for x in range(width)] for y in range(height)]
    if resource.despeckle:
        pixels = [row[:] for row in pixels]
        seen = bytearray(width * height)
        for y in range(height):
            for x in range(width):
                start = y * width + x
                if seen[start] or not pixels[y][x]:
                    continue
                seen[start] = 1
                stack = [start]
                small = []
                count = 0
                while stack:
                    index = stack.pop()
                    cy, cx = divmod(index, width)
                    count += 1
                    if count <= resource.despeckle:
                        small.append(index)
                    for ny in range(max(0, cy - 1), min(height, cy + 2)):
                        for nx in range(max(0, cx - 1), min(width, cx + 2)):
                            adjacent = ny * width + nx
                            if not seen[adjacent] and pixels[ny][nx]:
                                seen[adjacent] = 1
                                stack.append(adjacent)
                if count <= resource.despeckle:
                    for index in small:
                        cy, cx = divmod(index, width)
                        pixels[cy][cx] = 0
    return pixels
