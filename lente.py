"""Lucent 1.9.0 • painel de prévia para Nautilus 50 / GTK 4."""
from pathlib import Path
import importlib.util
import json
import logging
import os
import gi
gi.require_version('Gtk','4.0')
gi.require_version('Adw','1')
gi.require_version('Nautilus','4.1')
from gi.repository import Gtk, Gdk, Gio, GLib, GObject, Adw, Pango, Nautilus, Graphene, Gsk

ROOT=Path(__file__).resolve().with_name('lente_core')
def local(name):
    spec=importlib.util.spec_from_file_location('lente_'+name, ROOT/(name+'.py'))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

engine=local('engine')
CONFIG=Path(GLib.get_user_config_dir())/'lente-nautilus'/'panel.json'
LOG=logging.getLogger('Lucent')
VISIBLE=Gtk.Align.CENTER
CSS=None

def css():
    global CSS
    if CSS is None:
        style=Gtk.CssProvider()
        style.load_from_path(str(ROOT/'panel.css'))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),style,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+5)
        CSS=style

def settings():
    try:
        obj=json.loads(CONFIG.read_text())
        return bool(obj['show']),max(engine.PANEL_MIN_WIDTH,min(engine.PANEL_SAVED_MAX,int(obj['width'])))
    except (ValueError,OSError,TypeError,KeyError):
        return True,engine.PANEL_DEFAULT_WIDTH

def save(show,width):
    try:
        CONFIG.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
        GLib.file_set_contents(str(CONFIG),json.dumps(dict(show=show,width=int(width))).encode())
    except (OSError,GLib.Error):
        LOG.warning('Não foi possível gravar o tamanho do painel.')

def box(vertical=True,spacing=0,*classes):
    b=Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,spacing=spacing)
    for c in classes:b.add_css_class(c)
    return b

def label(text,*classes,center=False,wrap=False):
    w=Gtk.Label(xalign=0.5 if center else 0)
    w.set_text(str(text).replace('\x00','�').encode('utf8','replace').decode())
    if wrap:
        w.set_wrap(True)
        w.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        w.set_natural_wrap_mode(Gtk.NaturalWrapMode.WORD)
    else:
        w.set_ellipsize(Pango.EllipsizeMode.END)
    w.set_max_width_chars(36)
    for c in classes:w.add_css_class(c)
    return w

def button(icon,tip,cb,toggle=False,pixel_size=None):
    b=Gtk.ToggleButton() if toggle else Gtk.Button()
    b.set_icon_name(icon)
    if pixel_size is not None and isinstance(b.get_child(),Gtk.Image):b.get_child().set_pixel_size(pixel_size)
    b.set_tooltip_text(tip)
    b.update_property([Gtk.AccessibleProperty.LABEL],[tip])
    b.add_css_class('flat')
    b.set_focus_on_click(False)
    b.connect('toggled' if toggle else 'clicked',cb)
    return b

def symbol(name,size=46):
    w=Gtk.Image.new_from_icon_name(name)
    w.set_pixel_size(size)
    return w

def item_icon(icon,size=100):
    """Non-symbolic icons come from the active GNOME icon theme."""
    img=Gtk.Image.new_from_gicon(icon or Gio.ThemedIcon.new('folder'))
    img.set_pixel_size(size)
    img.set_halign(VISIBLE)
    return img

PREVIEW_MAX_W=engine.PREVIEW_MAX_W
PREVIEW_MAX_H=engine.PREVIEW_MAX_H
preview_size=engine.preview_size

def extension_chip(tag):
    # A centred, ellipsized Gtk.Label can be allocated only its minimum
    # (the ellipsis itself). The type badge must instead fit its text.
    chip=Gtk.Label(label=tag,xalign=.5,halign=VISIBLE)
    chip.add_css_class('lente-tag')
    chip.set_ellipsize(Pango.EllipsizeMode.NONE)
    if len(tag)>24:
        chip.set_wrap(True)
        chip.set_wrap_mode(Pango.WrapMode.CHAR)
        chip.set_max_width_chars(24)
    chip.set_tooltip_text(tag)
    return chip

class PhotoPreview(Gtk.Widget):
    """One height-for-width, transparent surface for images, PDF and video."""
    __gtype_name__='LentePhotoPreview'
    def __init__(self,texture,name,dimensions=None,tight=False):
        super().__init__()
        self.texture=texture
        self.tight=tight
        self.poster_size=(texture.get_width(),texture.get_height()) if texture else (dimensions or (16,9))
        self.w,self.h=self.poster_size
        self.paintable=None
        self.paintable_handlers=[]
        self.set_hexpand(True)
        self.set_valign(Gtk.Align.START)
        self.update_property([Gtk.AccessibleProperty.LABEL],['Prévia de '+name])

    def set_paintable(self,paintable):
        # A media stream is a Gdk.Paintable. It announces frame and size
        # changes; remeasure when needed.
        for obj,sid in self.paintable_handlers:
            if obj.handler_is_connected(sid):obj.disconnect(sid)
        self.paintable_handlers.clear()
        self.paintable=paintable
        if paintable is not None:
            self.paintable_handlers.append((paintable,paintable.connect('invalidate-size',self.paintable_size)))
            self.paintable_handlers.append((paintable,paintable.connect('invalidate-contents',self.paintable_frame)))
        self.paintable_size(paintable)

    def paintable_size(self,*_):
        w,h=self.poster_size
        if self.paintable is not None:
            pw=self.paintable.get_intrinsic_width()
            ph=self.paintable.get_intrinsic_height()
            ratio=self.paintable.get_intrinsic_aspect_ratio()
            if pw>0 and ph>0:w,h=pw,ph
            if ratio>0:w,h=ratio*h,h
        if (w,h)!=(self.w,self.h):
            self.w,self.h=w,h
            self.queue_resize()
        self.queue_draw()

    def paintable_frame(self,*_):
        # A frame invalidation normally changes pixels only; check intrinsic
        # geometry too in case a decoder learns its dimensions late.
        self.paintable_size()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self,orientation,for_size):
        if orientation==Gtk.Orientation.HORIZONTAL:
            return 0,(min(PREVIEW_MAX_W,max(1,round(PREVIEW_MAX_H*self.w/self.h))) if self.tight else min(300,PREVIEW_MAX_W)),-1,-1
        width=for_size if for_size>=0 else 300
        _,height=preview_size(self.w,self.h,width)
        return height,height,-1,-1

    def do_snapshot(self,snapshot):
        width,height=self.get_width(),self.get_height()
        if not width or not height:return
        w,h=preview_size(self.w,self.h,width,height)
        x,y=(width-w)/2,(height-h)/2
        rect=Graphene.Rect()
        rect.init(x,y,w,h)
        clip=Gsk.RoundedRect()
        clip.init_from_rect(rect,min(10,w/2,h/2))
        snapshot.push_rounded_clip(clip)
        if self.paintable is not None and (self.paintable.get_intrinsic_width()>0 or self.paintable.get_intrinsic_aspect_ratio()>0):
            point=Graphene.Point()
            point.init(x,y)
            snapshot.save()
            snapshot.translate(point)
            self.paintable.snapshot(snapshot,float(w),float(h))
            snapshot.restore()
        elif self.texture:
            snapshot.append_texture(self.texture,rect)
        else:
            color=Gdk.RGBA()
            color.parse('#222224')
            snapshot.append_color(color,rect)
            # A native icon is unnecessary for an empty frame if its Play
            # button or duration conveys the available action.
        snapshot.pop()

ROW_ICONS={
    'Vídeo':('video-x-generic-symbolic','media-playback-start-symbolic'),
    'Duração':('preferences-system-time-symbolic','document-open-recent-symbolic'),
    'Áudio':('audio-volume-high-symbolic','audio-x-generic-symbolic'),
    'Tamanho':('drive-harddisk-symbolic','document-properties-symbolic'),
    'Modificação':('x-office-calendar-symbolic','document-open-recent-symbolic'),
    'Dimensões':('view-fullscreen-symbolic','image-x-generic-symbolic'),
    'Captura':('document-open-recent-symbolic','preferences-system-time-symbolic'),
    'Câmera':('camera-photo-symbolic','image-x-generic-symbolic'),
    'Exposição':('camera-aperture-symbolic','aperture-symbolic','display-brightness-symbolic','weather-clear-symbolic'),
    'Itens visíveis':('folder-symbolic','view-list-symbolic'),
    'Entradas':('package-x-generic-symbolic','document-properties-symbolic'),
}

def row_icon(key):
    theme=Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    names=ROW_ICONS.get(key,())+('dialog-information-symbolic',)
    return next((name for name in names if theme.has_icon(name)),names[-1])

def file_identity(name,meta):
    tag='PASTA' if meta['kind']=='folder' else Path(name).suffix.lstrip('.').upper() or 'ARQUIVO'
    if meta['kind']=='video':
        res=engine.resolution_label(meta.get('video_wh'))
        if res:tag+=' · '+res
    return tag,engine.identity_description(name,meta)

def media_overlay(poster,play,duration=None):
    overlay=Gtk.Overlay(hexpand=True,halign=VISIBLE)
    overlay.set_child(poster)
    if play is not None:
        play.set_halign(VISIBLE);play.set_valign(VISIBLE)
        overlay.add_overlay(play)
        overlay.set_measure_overlay(play,False)
        overlay.set_clip_overlay(play,True)
    badge=None
    if duration:
        badge=label(duration,'lente-duration')
        badge.set_ellipsize(Pango.EllipsizeMode.NONE)
        badge.set_halign(Gtk.Align.END);badge.set_valign(Gtk.Align.END)
        badge.set_margin_end(8);badge.set_margin_bottom(8)
        badge.set_can_target(False)
        overlay.add_overlay(badge)
        overlay.set_measure_overlay(badge,False)
        overlay.set_clip_overlay(badge,True)
    return overlay,badge

def card(rows):
    group=box(True,0,'lente-card')
    for k,v in rows:
        line=box(False,8,'lente-row')
        ico=symbol(row_icon(k),14);ico.add_css_class('lente-info-icon')
        line.append(ico)
        key=label(k,'lente-muted','lente-label','lente-info-key')
        key.set_hexpand(True)
        key.set_tooltip_text(k)
        is_date=k in ('Modificação','Captura','Criação')
        shown=engine.display_date(v) if is_date else v
        val=label(shown,'lente-label','lente-info-value',wrap=True)
        if k in ('Dimensões','Câmera','Exposição','Vídeo','Áudio'):
            val.add_css_class('lente-info-chip')
        elif is_date:
            val.add_css_class('lente-date-chip')
        elif k=='Tamanho':
            val.add_css_class('lente-size-chip')
        val.set_lines(2)
        val.set_ellipsize(Pango.EllipsizeMode.END)
        val.set_max_width_chars(23)
        val.set_hexpand(True)
        val.set_halign(Gtk.Align.END)
        val.set_xalign(1)
        val.set_selectable(True)
        val.set_tooltip_text(str(shown))
        line.append(key);line.append(val)
        group.append(line)
    return group

def nodes(root,stop=()):
    queue=[root]
    while queue:
        w=queue.pop()
        yield w
        if isinstance(w,stop):continue
        child=w.get_first_child()
        while child:
            queue.append(child)
            child=child.get_next_sibling()

def typename(w):
    return w.__gtype__.name if w is not None else ''

def file_at(model,index):
    item=model.get_item(index)
    for _ in range(5):
        if isinstance(item,Nautilus.FileInfo):
            return Nautilus.FileInfo.get_location(item)
        if isinstance(item,Gio.File):
            return item
        if isinstance(item,Gtk.TreeListRow):
            item=item.get_item()
        elif isinstance(item,GObject.Object) and item.find_property('file'):
            item=item.get_property('file')
        elif isinstance(item,GObject.Object) and item.find_property('item'):
            item=item.get_property('item')
        else:break
    return None

def selected(model):
    bits=model.get_selection()
    count=bits.get_size()
    files=[]
    for n in range(min(count,128)):
        f=file_at(model,bits.get_nth(n))
        if f:files.append(f)
    return count,files

def get_view(slot):
    if slot is None:return None
    candidates=[]
    for view in nodes(slot,(Gtk.ColumnView,Gtk.GridView,Gtk.ListView,Gtk.Popover)):
        if not isinstance(view,(Gtk.ColumnView,Gtk.GridView,Gtk.ListView)):continue
        model=view.get_model()
        if model is None:continue
        score=4*int(view.get_mapped())+2*int(not isinstance(view,Gtk.ListView))+int('Nautilus' in typename(model))
        candidates.append((score,view))
    return max(candidates,key=lambda pair:pair[0])[1] if candidates else None

def later(ms,cb):
    def run():
        cb()
        return GLib.SOURCE_REMOVE
    return GLib.timeout_add(ms,run)

def remove(timer):
    if timer and GLib.MainContext.default().find_source_by_id(timer):
        GLib.source_remove(timer)

def disconnect(pairs):
    for obj,sid in pairs:
        if obj.handler_is_connected(sid):obj.disconnect(sid)
    pairs.clear()

class Panel:
    def __init__(self,win,toolbar,tabs,header):
        self.win=win
        self.closed=False
        self.stream_error_id=0
        self.stream_preview=None
        self.file_watch=None
        self.code_label=None
        self.code_spans=None
        self.idle=self.resize=self.rebind=self.wait=self.delay=0
        self.clamp_idle=self.align_tick=0
        self.clamping=False
        self.selection=None
        self.stream=self.model=self.slot=self.event=self.path=self.file=None
        self.bindings=[];self.watch=[];self.model_watch=[]
        self.generation=0
        self.want,self.width=settings()
        self.page=1
        self.pane=Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL,hexpand=True,vexpand=True)
        self.pane.set_resize_start_child(True)
        self.pane.set_resize_end_child(False)
        self.pane.set_shrink_start_child(True)
        self.pane.set_shrink_end_child(False)
        self.frame=box(True,0,'lente-pane')
        self.frame.set_size_request(engine.PANEL_MIN_WIDTH,-1)
        self.frame.set_visible(False)
        gtk_settings=Gtk.Settings.get_default()
        if gtk_settings is not None:
            self.animations(gtk_settings)
            self.bindings.append((gtk_settings,gtk_settings.connect('notify::gtk-enable-animations',self.animations)))
        style=Adw.StyleManager.get_default()
        self.appearance(style)
        for prop in ('dark','high-contrast'):
            self.bindings.append((style,style.connect('notify::'+prop,self.appearance)))
        head=box(False,4,'lente-toolbar')
        spacer=box(False);spacer.set_hexpand(True);head.append(spacer)
        head.append(button('window-close-symbolic','Fechar painel',lambda *_:self.toggle.set_active(False),pixel_size=13))
        self.frame.append(head)
        self.scroller=Gtk.ScrolledWindow(vexpand=True)
        self.scroller.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        self.frame.append(self.scroller)
        self.pane.set_end_child(self.frame)
        self.toggle=button('sidebar-show-right-symbolic','Lucent 1.9.0  ·  Prévia lateral  ·  Alt+P',self.toggled,True)
        self.shortcut=Gtk.ShortcutController.new()
        self.shortcut.set_scope(Gtk.ShortcutScope.MANAGED)
        self.shortcut.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string('<Alt>p'),
                                   Gtk.CallbackAction.new(self.on_shortcut)))
        # GObject references to the original tab view outlive its temporary unparenting.
        focus=win.get_focus()
        toolbar.set_content(None)
        try:
            self.pane.set_start_child(tabs)
            toolbar.set_content(self.pane)
            header.pack_end(self.toggle)
            win.add_controller(self.shortcut)
        except Exception:
            if self.pane.get_start_child()==tabs:self.pane.set_start_child(None)
            toolbar.set_content(tabs)
            raise
        if focus and focus.get_root()==win:focus.grab_focus()
        self.bindings.append((win,win.connect('notify::active-slot',self.switch)))
        self.bindings.append((self.pane,self.pane.connect('notify::position',self.resized)))
        # A resized window changes the allocation constraints even when
        # GTK leaves the split position unchanged. Recheck after layout.
        for prop in ('min-position','max-position'):
            self.bindings.append((self.pane,self.pane.connect('notify::'+prop,self.geometry_changed)))
        self.bindings.append((win,win.connect('unmap',self.unmap)))
        self.bindings.append((win,win.connect('map',self.switch)))
        self.toggle.set_active(self.want and (win.get_width()>=760 or win.get_width()<=1))
        self.switch()

    def animations(self,settings,*_):
        if settings.get_property('gtk-enable-animations'):self.frame.add_css_class('lente-animate')
        else:self.frame.remove_css_class('lente-animate')

    def appearance(self,style,*_):
        # Scoped colors: the user's global icon theme and Nautilus CSS are not touched.
        if style.get_dark() and not style.get_high_contrast():self.frame.add_css_class('lente-dark')
        else:self.frame.remove_css_class('lente-dark')
        if style.get_high_contrast():self.frame.add_css_class('lente-high-contrast')
        else:self.frame.remove_css_class('lente-high-contrast')
        self.update_code_palette(style)

    def update_code_palette(self,style=None):
        if getattr(self,'code_label',None) is None:return
        if style is None:style=Adw.StyleManager.get_default()
        self.code_label.set_markup(engine.code_markup(
            self.code_spans,style.get_dark(),style.get_high_contrast()))

    def source_preview(self,meta):
        source=meta.get('text','')
        spans=meta.get('code_spans') or [('plain',source)]
        # One horizontally/vertically scrollable native GTK surface. The
        # gutter is separate, so selecting/copying text never includes numbers.
        viewer=Gtk.ScrolledWindow()
        viewer.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC)
        viewer.set_propagate_natural_width(False)
        viewer.set_propagate_natural_height(True)
        viewer.set_max_content_height(310)
        viewer.set_min_content_width(0)
        viewer.add_css_class('lente-code-card')
        gutter=Gtk.Label(xalign=1,yalign=0,valign=Gtk.Align.START,
            label='\n'.join(str(i) for i in range(1,source.count('\n')+2)))
        gutter.add_css_class('lente-code-gutter')
        code=Gtk.Label(xalign=0,yalign=0,valign=Gtk.Align.START,selectable=True)
        code.set_wrap(False)
        code.set_ellipsize(Pango.EllipsizeMode.NONE)
        code.add_css_class('lente-source-text')
        row=box(False,0,'lente-source-row')
        row.append(gutter);row.append(code)
        viewer.set_child(row)
        self.code_label=code
        self.code_spans=spans
        self.update_code_palette()
        return viewer

    def on_shortcut(self,*_):
        if self.closed:return False
        self.toggle.set_active(not self.toggle.get_active())
        return True

    def split_bounds(self):
        span=self.pane.get_width()
        low=self.pane.get_property('min-position')
        high=self.pane.get_property('max-position')
        return span,low,high

    def clamp_split(self):
        if self.closed or self.clamping or not self.frame.get_visible():return
        span,low,high=self.split_bounds()
        if span<=1 or high<=0:return
        pos=self.pane.get_position()
        target=engine.clamp_panel_position(span,pos,low,high)
        if target==pos:return
        self.clamping=True
        try:self.pane.set_position(target)
        finally:self.clamping=False

    def geometry_changed(self,*_):
        if self.closed or self.clamping or not self.frame.get_visible():return
        # One deferred correction, no polling and no recurring idle source.
        if not self.clamp_idle:
            self.clamp_idle=GLib.idle_add(self.after_geometry)

    def after_geometry(self):
        self.clamp_idle=0
        self.clamp_split()
        return GLib.SOURCE_REMOVE

    def resized(self,*_):
        if self.closed or self.clamping or not self.frame.get_visible():return
        # Clamp during divider drag, not only on pointer release.
        self.clamp_split()
        self.geometry_changed()
        remove(self.resize)
        self.resize=later(380,self.remember)

    def remember(self):
        self.resize=0
        if self.closed or not self.frame.get_visible():return
        self.clamp_split()
        width=self.pane.get_width()-self.pane.get_position()
        if engine.PANEL_MIN_WIDTH<=width<=engine.PANEL_SAVED_MAX:
            self.width=width
            save(True,self.width)

    def cancel_panel_alignment(self):
        remove(self.resize)
        remove(self.clamp_idle)
        self.resize=self.clamp_idle=0
        if self.align_tick:
            self.pane.remove_tick_callback(self.align_tick)
            self.align_tick=0

    def toggled(self,b):
        if self.closed:return
        show=b.get_active()
        self.cancel_panel_alignment()
        self.frame.set_visible(show)
        if show:
            def align(pane,*_):
                if self.closed or not self.frame.get_visible():
                    self.align_tick=0
                    return False
                span,low,high=self.split_bounds()
                if span<=1 or high<=0 or self.frame.get_width()<=0:return True
                self.align_tick=0
                pane.set_position(engine.preferred_panel_position(span,self.width,low,high))
                self.clamp_split()
                return False
            self.align_tick=self.pane.add_tick_callback(align)
            self.switch()
        else:
            self.cancel()
            disconnect(self.watch);disconnect(self.model_watch)
            self.selection=None
            self.model=self.slot=None
            self.scroller.set_child(None)
            self.code_label=self.code_spans=None
            self.path=self.file=None
        if show!=self.want:
            self.want=show
            save(show,self.width)

    def unmap(self,*_):
        self.selection=None
        self.cancel()

    def close(self):
        self.closed=True
        self.code_label=self.code_spans=None
        self.selection=None
        self.cancel()
        self.cancel_panel_alignment()
        disconnect(self.watch);disconnect(self.model_watch);disconnect(self.bindings)
        self.model=self.slot=self.win=self.file=None

    def stop(self):
        if self.stream:
            stream=self.stream
            self.stream=None
            if self.stream_error_id:
                stream.disconnect(self.stream_error_id)
                self.stream_error_id=0
            if self.stream_preview is not None:
                self.stream_preview.set_paintable(None)
                self.stream_preview=None
            stream.pause()
            stream.clear()

    def cancel(self):
        if getattr(self,'file_watch',None) is not None:
            self.file_watch.close()
            self.file_watch=None
        self.generation+=1
        for timer in [self.idle,self.wait,self.rebind,self.delay]:remove(timer)
        self.idle=self.wait=self.rebind=self.delay=0
        if self.event:self.event.cancel()
        self.event=None
        self.stop()

    def switch(self,*_):
        if self.closed or not self.frame.get_visible():return
        disconnect(self.watch);disconnect(self.model_watch)
        self.model=None
        self.slot=self.win.get_property('active-slot')
        if self.slot:
            for prop in ('selection','location','loading','view-mode','files-view-mode'):
                if self.slot.find_property(prop):
                    self.watch.append((self.slot,self.slot.connect('notify::'+prop,self.changed)))
            self.watch.append((self.slot,self.slot.connect('map',self.changed)))
        self.changed()

    def changed(self,*_):
        if self.closed or not self.frame.get_visible() or not self.win.get_mapped():return
        if self.idle:return
        remove(self.rebind)
        self.rebind=0
        self.idle=GLib.idle_add(self.follow,priority=GLib.PRIORITY_DEFAULT)

    def follow(self,attempt=0):
        self.idle=self.rebind=0
        if self.closed or not self.frame.get_visible() or not self.win.get_mapped():return
        view=get_view(self.slot)
        model=view.get_model() if view is not None else None
        if model!=self.model:
            disconnect(self.model_watch)
            self.model=model
            if model is not None:
                self.model_watch.append((model,model.connect('selection-changed',self.changed)))
                self.model_watch.append((view,view.connect('notify::model',self.changed)))
                self.model_watch.append((view,view.connect('unmap',self.changed)))
        if model is None:
            if attempt<5:
                self.rebind=later(100,lambda:self.follow(attempt+1))
            else:
                self.cancel()
                self.selection=self.path=self.file=None
                self.blank('folder-symbolic','Sem lista de arquivos','Use a grade ou a lista do Nautilus.')
            return
        try:
            count,files=selected(model)
        except Exception:
            count,files=1,[]
        if count and not files and attempt<3:
            self.rebind=later(55,lambda:self.follow(attempt+1))
            return
        self.choose(count,files)

    def choose(self,count,files,manual=False):
        key=(self.slot,count,tuple(f.get_uri() for f in files))
        if not manual and self.selection==key:return
        self.cancel()
        self.selection=key
        self.page=1
        self.path=self.file=None
        self.scroller.set_sensitive(False)
        engine.trace('seleção '+str(count))
        def show():
            self.delay=0
            self.display(count,files)
        if manual:show()
        else:self.delay=later(24 if count else 60,show)

    def display(self,count,files):
        self.path=self.file=None
        if not count:
            self.blank('sidebar-show-right-symbolic','Selecione um arquivo',
                       'Use as setas para percorrer a pasta. A prévia acompanha a seleção.')
        elif not files:
            self.blank('dialog-information-symbolic','Seleção indisponível','Clique com o botão direito e escolha “Mostrar na prévia”.')
        elif count>1:
            self.multiple(count,files)
        else:
            self.file=files[0]
            self.path=self.file.get_path() if self.file.is_native() else None
            if not self.path or self.path.startswith('/run/user/'+str(os.getuid())+'/gvfs/'):
                self.blank('folder-remote-symbolic','Arquivo remoto','A prévia automática está limitada a caminhos locais.')
            else:
                self.load()

    def manual(self,files,count):
        if not self.toggle.get_active():self.toggle.set_active(True)
        self.choose(count,files[:128],True)

    def request(self,callback,progressive=False):
        gen=self.generation
        def show(value,partial=False):
            if self.closed or gen!=self.generation:return
            remove(self.wait)
            self.wait=0
            if isinstance(value,engine.Failure):
                self.blank('dialog-warning-symbolic','Leitura interrompida',value.message+' ['+value.code+']')
                return
            try:
                callback(value)
                job.log('painel parcial' if partial else 'painel atualizado')
            except Exception as exc:
                LOG.warning('Lucent L30: %s',type(exc).__name__)
                if not partial:
                    self.blank('dialog-warning-symbolic','Prévia indisponível','Falha ao exibir o conteúdo ('+type(exc).__name__+'). [L30]')
        job=engine.Request(show,(lambda data:show(data,True)) if progressive else None)
        self.event=job
        return job

    def load(self):
        self.cancel()
        # Monitor only the selected local path, including atomic replacements.
        # A debounce coalesces write bursts; switching selection closes the monitor.
        selected_path=self.path
        gen=self.generation
        def modified():
            if not self.closed and gen==self.generation and self.path==selected_path:
                self.refresh()
        try:self.file_watch=engine.FileWatch(selected_path,modified)
        except (GLib.Error,ValueError,OSError):self.file_watch=None
        self.scroller.set_sensitive(False)
        self.wait=later(140,self.busy)
        self.request(self.render,True).start(self.path,self.page)

    def busy(self):
        self.wait=0
        content=self.body()
        s=Gtk.Spinner(spinning=True,halign=VISIBLE,margin_top=48)
        content.append(s)
        content.append(label('Preparando prévia…','lente-muted',center=True))

    def body(self):
        self.code_label=self.code_spans=None
        self.scroller.set_sensitive(True)
        body=box(True,12,'lente-body')
        self.scroller.set_child(body)
        self.scroller.get_vadjustment().set_value(0)
        return body

    def blank(self,icon,title,desc=''):
        content=self.body()
        pad=box(True,10,'lente-blank')
        img=symbol(icon,52)
        img.set_margin_top(25)
        img.add_css_class('lente-muted')
        pad.append(img)
        pad.append(label(title,'lente-heading',center=True,wrap=True))
        if desc:pad.append(label(desc,'lente-muted',wrap=True,center=True))
        content.append(pad)

    def multiple(self,n,files):
        body=self.body()
        body.append(symbol('edit-select-all-symbolic'))
        body.append(label(f'{n} itens selecionados','lente-heading',center=True,wrap=True))
        local_paths=[f.get_path() for f in files if f.is_native() and f.get_path() and '/gvfs/' not in f.get_path()]
        detail=label('Calculando…','lente-muted',center=True,wrap=True)
        body.append(detail)
        self.names(body,[f.get_basename() or '—' for f in files[:8]])
        def result(data):
            if not data:detail.set_text('Tamanho indisponível');return
            size,k=data
            suffix=' · amostra de até 128 itens' if n>128 else ''
            detail.set_text(f'{GLib.format_size(size)} em {k} arquivos locais'+suffix+'\nSem somar o conteúdo de pastas.')
        self.request(result).batch(local_paths)

    def names(self,body,names):
        if not names:return
        block=box(True,0,'lente-card')
        for text in names:
            l=label(text,'lente-row','lente-label')
            l.set_tooltip_text(l.get_text())
            block.append(l)
        body.append(block)

    def refresh(self,*_):
        engine.invalidate(self.path)
        if self.path:self.load()
        else:
            self.selection=None
            self.changed()

    def open_file(self,f):
        if not f:return
        gen=self.generation
        def done(launcher,res):
            try:launcher.launch_finish(res)
            except GLib.Error as err:
                if not self.closed and gen==self.generation and not err.matches(Gio.io_error_quark(),Gio.IOErrorEnum.CANCELLED):
                    self.blank('dialog-warning-symbolic','Não foi possível abrir o arquivo.')
        Gtk.FileLauncher.new(f).launch(self.win,None,done)

    def render(self,data):
        if not data:
            self.blank('dialog-warning-symbolic','Prévia indisponível','Leitura interrompida. Selecione novamente o arquivo. [L07]')
            return
        meta,raw=data
        kind=meta['kind']
        body=self.body()
        tex=None
        if raw:
            w,h=meta['wh']
            tex=Gdk.MemoryTexture.new(w,h,Gdk.MemoryFormat.R8G8B8A8,raw,w*4)
        name=self.file.get_basename() or '/'
        if kind in ('video','audio'):
            media=box(True,6)
            body.append(media)
            controls_box=box(True,4)
            play=None
            if meta.get('play'):
                play=button('media-playback-start-symbolic','Reproduzir',lambda *_:self.play(
                    controls_box,poster,play,kind,badge))
                play.add_css_class('lente-play-overlay' if kind=='video' else 'lente-play')
                if kind=='video' and isinstance(play.get_child(),Gtk.Image):play.get_child().set_pixel_size(24)
                play.set_halign(VISIBLE)
            badge=None
            if kind=='video' and (tex or meta.get('play')):
                poster=PhotoPreview(tex,name,meta.get('video_wh'),tight=True)
                if tex:
                    # Allow thumbnail zoom with mouse and keyboard.
                    poster.set_focusable(True)
                    poster.set_tooltip_text('Duplo clique ou Enter para ampliar a miniatura')
                    gesture=Gtk.GestureClick(button=1)
                    gesture.connect('released',lambda _,n,*args:self.large(tex) if n==2 else None)
                    poster.add_controller(gesture)
                    keys=Gtk.EventControllerKey()
                    def enlarge(_,key,*args):
                        if key in (Gdk.KEY_Return,Gdk.KEY_KP_Enter,Gdk.KEY_space):
                            self.large(tex);return True
                        return False
                    keys.connect('key-pressed',enlarge)
                    poster.add_controller(keys)
                overlay,badge=media_overlay(poster,play,meta.get('duration_label'))
                media.append(overlay)
            else:
                poster=symbol('audio-x-generic-symbolic' if kind=='audio' else 'video-x-generic-symbolic',62)
                poster.set_halign(VISIBLE)
                media.append(poster)
                if play:controls_box.append(play)
            media.append(controls_box)
        elif tex:
            body.append(PhotoPreview(tex,name))
        elif kind=='text' and engine.source_language(name):
            body.append(self.source_preview(meta))
        elif kind=='text':
            text=label(meta.get('text',''),'lente-code',wrap=True)
            text.set_selectable(True)
            text.set_valign(Gtk.Align.START)
            viewer=Gtk.ScrolledWindow()
            viewer.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
            viewer.set_propagate_natural_height(True)
            viewer.set_max_content_height(PREVIEW_MAX_H)
            viewer.add_css_class('card')
            viewer.set_child(text)
            body.append(viewer)
        elif kind=='folder':
            body.append(item_icon(meta.get('icon')))
        else:
            body.append(symbol({'archive':'package-x-generic-symbolic','pdf':'x-office-document-symbolic'}.get(kind,'text-x-generic-symbolic'),62))
        if meta.get('pages',0)>1:
            self.page=meta['page']
            controls=box(False,10)
            controls.set_halign(VISIBLE)
            for delta,ic,tip in [(-1,'go-previous-symbolic','Página anterior'),(1,'go-next-symbolic','Próxima página')]:
                btn=button(ic,tip,lambda _,d=delta:self.turn(d))
                btn.set_sensitive(1<=self.page+delta<=meta['pages'])
                controls.append(btn)
                if delta==-1:controls.append(label(f"{self.page} / {meta['pages']}",'lente-page',center=True))
            body.append(controls)
        tag,description=file_identity(name,meta)
        identity=box(True,4,'lente-identity')
        title=label(name,'lente-heading',center=True,wrap=True)
        title.set_lines(3);title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        title.set_selectable(True);title.set_tooltip_text(name)
        identity.append(title)
        identity.append(extension_chip(tag))
        identity.append(label(description,'lente-muted','lente-description',center=True,wrap=True))
        body.append(identity)
        actions=box(False,8,'lente-actions')
        actions.set_halign(VISIBLE)
        actions.append(button('document-open-symbolic','Abrir arquivo',lambda _,f=self.file:self.open_file(f),pixel_size=13))
        if tex and kind!='video':
            actions.append(button('edit-find-symbolic','Ampliar prévia',lambda *_:self.large(tex),pixel_size=13))
        actions.append(button('edit-copy-symbolic','Copiar caminho',lambda b,path=self.path:self.copy(b,path),pixel_size=13))
        body.append(actions)
        if meta['rows']:
            info=box(True,7)
            info.append(label('Detalhes','lente-section'))
            info.append(card(meta['rows']))
            body.append(info)
        if meta.get('note'):body.append(label(meta['note'],'lente-muted',wrap=True,center=True))
        if meta.get('list'):
            body.append(label('Conteúdo','heading'))
            self.names(body,meta['list'])

    def turn(self,delta):
        self.page+=delta
        self.load()

    def copy(self,b,path):
        b.get_clipboard().set(path)
        b.set_icon_name('object-select-symbolic')
        if isinstance(b.get_child(),Gtk.Image):b.get_child().set_pixel_size(13)
        b.set_tooltip_text('Caminho copiado')
        def reset():
            b.set_icon_name('edit-copy-symbolic')
            if isinstance(b.get_child(),Gtk.Image):b.get_child().set_pixel_size(13)
            b.set_tooltip_text('Copiar caminho')
        later(1200,reset)

    def large(self,tex):
        dialog=Adw.Dialog(title='Ampliar prévia',content_width=min(1080,max(300,self.win.get_width()-90)),
                          content_height=min(900,max(260,self.win.get_height()-90)))
        bar=Adw.ToolbarView()
        bar.add_top_bar(Adw.HeaderBar())
        pic=Gtk.Picture.new_for_paintable(tex)
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        pic.set_can_shrink(True)
        bar.set_content(pic);dialog.set_child(bar)
        dialog.present(self.win)

    def play(self,controls_box,poster,play,kind,badge=None):
        if self.stream or not self.path:return
        for child in list(nodes(controls_box))[1:]:
            if child.get_parent()==controls_box and child!=play:controls_box.remove(child)
        # GTK selects its native media backend (and any available hardware
        # decoder). Do not force a GPU-specific pipeline or lose CPU fallback.
        stream=Gtk.MediaFile.new_for_filename(self.path)
        self.stream=stream
        play.set_visible(False)
        if badge is not None:badge.set_visible(False)
        visual=poster if kind=='video' and isinstance(poster,PhotoPreview) else None
        if visual is not None:
            self.stream_preview=visual
            visual.set_paintable(stream)
        controls=Gtk.MediaControls.new(stream)
        controls_box.append(controls)
        def failed(s,*_):
            if s!=self.stream or not s.get_error():return
            self.stop()
            controls_box.remove(controls)
            play.set_visible(True)
            if badge is not None:badge.set_visible(True)
            controls_box.append(label('Não foi possível reproduzir aqui. Abra o arquivo pelo Nautilus.',
                      'lente-muted',center=True,wrap=True))
        self.stream_error_id=stream.connect('notify::error',failed)
        if stream.get_error():failed(stream)
        else:stream.play()

# Nautilus has no public panel API. Use only the exact toolbar/tab structure
# from Nautilus 50. A foreign or newer layout is left alone.
PANELS={}
PENDING={}
OBSERVER=None

def attach(win,tries=0):
    PENDING.pop(win,None)
    if win in PANELS:return False
    app=Gio.Application.get_default()
    if not app or win not in app.get_windows():return False
    if not win.find_property('active-slot'):return False
    tree=list(nodes(win,(Adw.TabView,Gtk.ColumnView,Gtk.GridView,Gtk.ListView,Gtk.Popover)))
    toolbar=next((w for w in tree if isinstance(w,Adw.ToolbarView) and isinstance(w.get_content(),Adw.TabView)),None)
    top=next((w for w in tree if typename(w)=='NautilusToolbar'),None)
    header=next((w for w in nodes(top) if isinstance(w,Adw.HeaderBar)),None) if top else None
    if not toolbar or not header or not win.get_mapped():
        if tries<16:
            PENDING[win]=later(160,lambda:attach(win,tries+1))
        return False
    try:
        css()
        PANELS[win]=Panel(win,toolbar,toolbar.get_content(),header)
    except Exception:
        LOG.exception('Não foi possível iniciar o painel Lucent.')
    return False

def added(app,win):
    if typename(win)=='NautilusWindow' and win not in PENDING and win not in PANELS:
        PENDING[win]=GLib.idle_add(attach,win)

def removed(app,win):
    remove(PENDING.pop(win,0))
    view=PANELS.pop(win,None)
    if view:view.close()

def boot(n=0):
    global OBSERVER
    app=Gio.Application.get_default()
    if not isinstance(app,Gtk.Application):
        if n<15:later(250,lambda:boot(n+1))
        return False
    if OBSERVER is None:
        OBSERVER=(app.connect('window-added',added),app.connect('window-removed',removed))
    for win in app.get_windows():added(app,win)
    return False

class LenteProvider(GObject.GObject,Nautilus.MenuProvider):
    __gtype_name__='LenteNautilusProvider'
    def __init__(self):
        super().__init__()
        engine.trace('extensão carregada')
        GLib.idle_add(boot)

    def context(self):
        app=Gio.Application.get_default()
        return app.get_active_window() if isinstance(app,Gtk.Application) else None

    def item(self,key,title,callback,tip=''):
        item=Nautilus.MenuItem(name='Lente::'+key,label=title,tip=tip or title)
        item.connect('activate',lambda *_:callback())
        return item

    def get_file_items(self,files):
        if not files:return []
        win=self.context()
        if not win:return []
        count=len(files)
        locations=[Nautilus.FileInfo.get_location(f) for f in files[:128]]
        items=[]
        if win not in PANELS:added(Gio.Application.get_default(),win)
        else:
            items.append(self.item('preview','Mostrar na prévia',
                lambda: PANELS[win].manual(locations,count) if win in PANELS else None))
        return items

    def get_background_items(self,current_folder):
        return []


# Extension loaders can instantiate MenuProvider lazily.
GLib.idle_add(boot)
