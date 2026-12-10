from copy import deepcopy
import json
import shutil
import subprocess
from pathlib import Path
import pytest
from fontstudio.core.model import Project, Resource, Glyph, BuiltResource, BuildResult, Layout
from fontstudio.core.screen_layout import compose_layout, automatic_items
from fontstudio.exporters.raw import render_bundle
from fontstudio.project.storage import save_project, load_project


def node(identity='a', resource='font1', key='A', x=0, y=0):
    return dict(id=identity, resource_id=resource, key=key, x=x, y=y)


@pytest.fixture
def scene(tmp_path):
    font = Resource(text='AB ', font_path=str(tmp_path/'font.ttf'), font_hash='ab'*32, width=3, height=2)
    icon = Resource(id='icon', kind='image', image_path=str(tmp_path/'icon.png'), image_hash='cd'*32, width=2, height=2)
    project = Project(resources=[font, icon], screen_width=12, screen_height=8, screen_layout_enabled=True,
                      screen_items=[node(x=1,y=2), node('b',key='B',x=5,y=1), node('i','icon','icon',9,4)])
    result = BuildResult([BuiltResource(deepcopy(font),[
        Glyph('A',[[1,0,1],[0,1,0]],3,ord('A')), Glyph('B',[[1,1,0],[1,0,1]],4,ord('B')),
        Glyph(' ',[[0,0,0],[0,0,0]],2,ord(' '))]),
        BuiltResource(deepcopy(icon),[Glyph('icon',[[1,0],[1,1]],2)])])
    return project,result


@pytest.mark.parametrize('mode',['row','column','page'])
@pytest.mark.parametrize('active_low',[False,True])
def test_composition_uses_true_pixels_and_transparent_or(scene,mode,active_low):
    project,result=scene
    project.layout=Layout(mode=mode,active_low=active_low,reverse_x=True,reverse_y=True,bit_order='msb')
    c=compose_layout(project,result)
    assert not c.missing and not c.clipped
    assert c.pixels[2][1:4]==[1,0,1]
    assert c.pixels[4][9:11]==[1,0]
    project.screen_items.append(node('overlap',key='B',x=1,y=2))
    assert compose_layout(project,result).pixels[2][1:4]==[1,1,1]
    assert result.resources[0].glyphs[0].pixels==[[1,0,1],[0,1,0]]


def test_clipping_and_missing_never_mutate_layout(scene):
    project,result=scene
    project.screen_items=[node(x=-1,y=-1),node('missing',resource='gone')]
    before=deepcopy(project)
    c=compose_layout(project,result)
    assert c.clipped and c.missing==['missing']
    assert c.pixels[0][0]==1 and sum(map(sum,c.pixels))==1
    assert project==before
    with pytest.raises(ValueError,match='引用缺失'):
        render_bundle(project,result)
    project.screen_layout_enabled=False
    with pytest.raises(ValueError,match='引用缺失'):
        render_bundle(project,result)
    assert project==before or not project.screen_layout_enabled
    expected = deepcopy(before)
    expected.screen_layout_enabled = False
    assert project == expected

@pytest.mark.parametrize('per_glyph',[False,True])
@pytest.mark.parametrize('template',['standard','c51'])
def test_layout_export_roundtrip_and_compile(scene,tmp_path,per_glyph,template):
    project,result=scene
    project.template=template
    # Built resource parameters are unchanged by project-level template selection.
    save_project(project,tmp_path/'layout.fontproj')
    loaded=load_project(tmp_path/'layout.fontproj')
    assert loaded==project
    files=render_bundle(loaded,result,per_glyph=per_glyph)
    manifest=json.loads(files['fontstudio_assets.json'])
    layout=manifest['screen_layout']
    assert [n['glyph_index'] for n in layout['items']]==[0,1,3]
    assert [(n['x'],n['y']) for n in layout['items']]==[(1,2),(5,1),(9,4)]
    assert ('array' in layout['items'][0])==per_glyph
    assert render_bundle(loaded,result,per_glyph=per_glyph)==files
    gcc=shutil.which('gcc') or r'E:\mingw64\mingw64\bin\gcc.exe'
    if not Path(gcc).exists(): pytest.skip('GCC unavailable')
    for name,data in files.items(): (tmp_path/name).write_bytes(data)
    (tmp_path/'check.c').write_text('#include "fontstudio_assets_layout.h"\nint main(void){return FONTSTUDIO_ASSETS_LAYOUT_COUNT != 3 || fontstudio_assets_layout[2].glyph_index != 3 || fontstudio_assets_layout[0].x != 1;}\n')
    run=subprocess.run([gcc,'-std=c99','-Wall','-Werror',str(tmp_path/'check.c'),'-o',str(tmp_path/'check.exe')],capture_output=True,text=True)
    assert run.returncode==0,run.stderr
    assert subprocess.run([str(tmp_path/'check.exe')]).returncode==0


def test_automatic_conversion_wrap_alignment_and_image(scene):
    project,result=scene
    assert automatic_items(result.resources[0],'AB A',7,0)==[('A',0,0),('B',3,0),(' ',0,4),('A',2,4)]
    assert automatic_items(result.resources[0],'A',7,1)==[('A',2,0)]
    assert automatic_items(result.resources[0],'A',7,2)==[('A',4,0)]
    assert automatic_items(result.resources[1],'ignored',12)==[('icon',0,0)]
    assert automatic_items(None,'A',12)==[]


def test_empty_enabled_layout_has_valid_zero_count_header(scene):
    project,result=scene
    project.screen_items=[]
    files=render_bundle(project,result)
    assert b'LAYOUT_COUNT 0' in files['fontstudio_assets_layout.h']
    project.screen_layout_enabled=False
    assert 'fontstudio_assets_layout.h' not in render_bundle(project,result)
