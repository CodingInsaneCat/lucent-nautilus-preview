"""Interface de organização. Importada pela extensão Lente, sem serviços residentes."""
import json
from pathlib import Path
from gi.repository import Adw, Gio, GLib, Gtk, Pango

WORKER=Path(__file__).with_name('organizer.py')
KINDS=['Todos','Pastas','Imagens','Vídeos','Áudio','Documentos','Compactados']
IMAGE_INPUT=set('jpg jpeg png webp bmp tif tiff avif'.split())

def run(req,done,timeout=18):
    """GIO communicates asynchronously; UI never scans or decodes directly."""
    try:
        proc=Gio.Subprocess.new(['/usr/bin/python3','-B',str(WORKER)],
            Gio.SubprocessFlags.STDIN_PIPE|Gio.SubprocessFlags.STDOUT_PIPE|Gio.SubprocessFlags.STDERR_SILENCE)
    except GLib.Error as e:
        done(None,str(e));return
    timed=[False]
    def stop():
        timed[0]=True
        proc.force_exit()
        return GLib.SOURCE_REMOVE
    timer=GLib.timeout_add_seconds(timeout,stop)
    def finished(p,result):
        if not timed[0]:GLib.source_remove(timer)
        try:
            _,out,_=p.communicate_utf8_finish(result)
            if timed[0]:raise ValueError('Tempo limite excedido. A operação pode ter sido parcialmente concluída.')
            data=json.loads(out)
            if 'error' in data:raise ValueError(data['error'])
            value=data['result']
        except (GLib.Error,ValueError,KeyError,TypeError) as e:
            done(None,str(e) or 'Operação interrompida.');return
        done(value,None)
    proc.communicate_utf8_async(json.dumps(req),None,finished)

def box(vertical=True,spacing=10):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,spacing=spacing)

def label(value,heading=False):
    w=Gtk.Label(label=str(value),xalign=0,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR)
    if heading:w.add_css_class('heading')
    return w

def btn(value,callback,icon=None):
    w=Gtk.Button(label=value) if not icon else Gtk.Button(icon_name=icon,tooltip_text=value)
    w.connect('clicked',lambda *_:callback())
    return w

def clear(w):
    while (child:=w.get_first_child()) is not None:w.remove(child)

def field(parent,title,widget):
    parent.append(label(title,True));parent.append(widget)

def icon_label(text,icon,callback,flat=False):
    w=Gtk.Button()
    row=box(False,8)
    img=Gtk.Image.new_from_icon_name(icon);img.set_pixel_size(16)
    row.append(img)
    title=Gtk.Label(label=text,xalign=0,ellipsize=Pango.EllipsizeMode.END)
    title.set_hexpand(True)
    row.append(title);w.set_child(row);w.set_tooltip_text(text)
    w.connect('clicked',lambda *_:callback())
    if flat:w.add_css_class('flat')
    return w

def local_selection(files,count):
    if not 0<count<=128 or len(files)!=count:return []
    paths=[]
    for f in files:
        if not f or not f.is_native():return []
        p=f.get_path()
        if not p or p in ('/run','/proc','/sys','/dev') or p.startswith(('/run/','/proc/','/sys/','/dev/')):return []
        paths.append(p)
    return paths

def notify(win,title,body):
    d=Adw.AlertDialog(heading=title,body=body)
    d.add_response('ok','OK')
    d.set_default_response('ok')
    d.present(win)

class Window:
    def __init__(self,win,title):
        self.win=win;self.alive=True;self.generation=0
        self.dialog=Adw.Dialog(title=title,content_width=540,content_height=640)
        self.dialog.connect('closed',lambda *_:setattr(self,'alive',False))
        bar=Adw.ToolbarView()
        bar.add_top_bar(Adw.HeaderBar())
        scroll=Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        self.body=box()
        for n in ('top','bottom','start','end'):getattr(self.body,'set_margin_'+n)(16)
        scroll.set_child(self.body);bar.set_content(scroll)
        self.dialog.set_child(bar)
        self.dialog.present(win)

    def page(self):
        self.generation+=1
        clear(self.body)

    def request(self,req,callback,timeout=18):
        generation=self.generation
        def finish(result,error):
            if self.alive and generation==self.generation:callback(result,error)
        run(req,finish,timeout)

class Collections(Window):
    def __init__(self,win,root=None,container=None):
        self.embedded=container is not None
        if self.embedded:
            self.win=win;self.alive=True;self.generation=0
            self.dialog=win;self.body=container
        else:super().__init__(win,'Pastas inteligentes')
        self.root=root or ''
        self.view='home'
        if not self.embedded:self.home()

    def home(self):
        self.page();self.view='home'
        create=icon_label('Nova pasta inteligente','folder-new-symbolic',lambda:self.form())
        create.add_css_class('suggested-action');self.body.append(create)
        self.body.append(label('Pastas inteligentes',True))
        saved=box();self.body.append(saved)
        status=label('Carregando…');self.body.append(status)
        def done(data,error):
            if error:status.set_text(error);return
            status.set_text('')
            if not data['collections']:saved.append(label('Nenhuma coleção criada.'))
            for c in data['collections']:
                row=box(False,5)
                open_btn=icon_label(c['name'],'folder-saved-search-symbolic',lambda c=c:self.results(c=c),True)
                open_btn.set_hexpand(True)
                edit=btn('Editar regras',lambda c=c:self.form(c),'document-edit-symbolic')
                row.append(open_btn);row.append(edit);saved.append(row)
        self.request(dict(action='collections'),done)

    def form(self,previous=None):
        self.page();self.view='form'
        self.body.append(icon_label('Voltar','go-previous-symbolic',self.home,True))
        self.body.append(label('Editar coleção' if previous else 'Nova coleção',True))
        c=previous or {}
        name=Gtk.Entry(text=c.get('name',''),placeholder_text='Ex.: Fotos recentes',max_length=60)
        root=Gtk.Entry(text=c.get('root',self.root),placeholder_text='/home/usuario/Imagens')
        root.set_hexpand(True);root.set_width_chars(8);root.set_max_width_chars(16)
        folder=box(False,5);folder.append(root)
        def choose():
            dialog=Gtk.FileDialog(title='Escolher pasta')
            def done(d,res):
                try:
                    f=d.select_folder_finish(res)
                    if f and f.is_native():root.set_text(f.get_path())
                except GLib.Error:pass
            dialog.select_folder(self.win,None,done)
        folder.append(btn('Escolher pasta',choose,'folder-open-symbolic'))
        kind=Gtk.DropDown.new_from_strings(KINDS)
        kind.set_selected(KINDS.index(c.get('kind','Todos')))
        pattern=Gtk.Entry(text=c.get('pattern',''),placeholder_text='Opcional: parte do nome',max_length=120)
        days=Gtk.SpinButton.new_with_range(0,3650,1);days.set_value(c.get('days',0))
        recursive=Gtk.CheckButton(label='Incluir subpastas',active=bool(c.get('recursive',True)))
        for title,w in [('Nome da coleção',name),('Pasta pesquisada',folder),('Tipo de item',kind),
                        ('Nome contém',pattern),('Modificado nos últimos N dias (0 = qualquer data)',days)]:
            field(self.body,title,w)
        if c.get('tag'):
            self.body.append(label('Filtro legado preservado: '+c['tag']))
        self.body.append(recursive)
        self.body.append(label('Arquivos ficam onde estão. A busca é feita ao abrir ou atualizar a coleção.'))
        status=label('');self.body.append(status)
        def save():
            rule=dict(name=name.get_text(),root=root.get_text(),kind=KINDS[kind.get_selected()],
                 pattern=pattern.get_text(),tag=c.get('tag',''),days=days.get_value_as_int(),recursive=recursive.get_active())
            save_button.set_sensitive(False)
            status.set_text('Salvando…')
            def done(data,error):
                save_button.set_sensitive(True)
                if error:status.set_text(error)
                else:self.results(c=data)
            self.request(dict(action='save',collection=rule,previous=c.get('name')),done)
        save_button=btn('Salvar coleção',save);save_button.add_css_class('suggested-action')
        self.body.append(save_button)
        if previous:
            def delete():
                d=Adw.AlertDialog(heading='Excluir a coleção?',body='Somente a regra será removida. Nenhum arquivo será apagado.')
                d.add_response('cancel','Cancelar');d.add_response('delete','Excluir regra')
                d.set_close_response('cancel');d.set_response_appearance('delete',Adw.ResponseAppearance.DESTRUCTIVE)
                def response(_,r):
                    if r=='delete':
                        self.request(dict(action='delete',name=c['name']),lambda _,e:status.set_text(e) if e else self.home())
                d.connect('response',response);d.present(self.dialog)
            self.body.append(btn('Excluir coleção',delete))

    def results(self,c):
        self.page();self.view='results'
        head=box(False,5)
        back=icon_label('Voltar','go-previous-symbolic',self.home,True);back.set_hexpand(True);head.append(back)
        head.append(btn('Atualizar',lambda:self.results(c),'view-refresh-symbolic'))
        head.append(btn('Editar',lambda:self.form(c),'document-edit-symbolic'))
        self.body.append(head)
        self.body.append(label(c['name'],True))
        self.body.append(label(c['root']))
        status=label('Buscando arquivos…');self.body.append(status)
        resultbox=box(True,5);self.body.append(resultbox)
        req=dict(action='scan',collection=c)
        def done(data,error):
            if error:status.set_text(error);return
            msg=f"{len(data['paths'])} resultado(s)"
            if data['limited']:msg+=' · limite de busca atingido; refine os filtros.'
            if data.get('skipped'):msg+=f" · {data['skipped']} entrada(s) indisponível(is)."
            if data.get('stale'):msg+=f" · {data['stale']} item(ns) movido(s) ou ausente(s)."
            status.set_text(msg)
            for p in data['paths']:
                row=box(False,5)
                open_btn=Gtk.Button();content=box(True,2)
                name=Gtk.Label(label=Path(p).name,xalign=0,ellipsize=Pango.EllipsizeMode.MIDDLE,max_width_chars=22)
                sub=Gtk.Label(label=str(Path(p).parent),xalign=0,ellipsize=Pango.EllipsizeMode.MIDDLE,max_width_chars=22)
                sub.add_css_class('dim-label');sub.add_css_class('caption')
                content.append(name);content.append(sub);open_btn.set_child(content)
                open_btn.set_hexpand(True);open_btn.set_tooltip_text(p)
                open_btn.connect('clicked',lambda _,p=p:self.open(p))
                row.append(open_btn)
                row.append(btn('Abrir pasta de origem',lambda p=p:self.open(str(Path(p).parent)),'folder-open-symbolic'))
                resultbox.append(row)
        self.request(req,done)

    def open(self,path):
        f=Gio.File.new_for_path(path)
        def done(launcher,res):
            try:launcher.launch_finish(res)
            except GLib.Error as e:notify(self.win,'Não foi possível abrir',e.message)
        Gtk.FileLauncher.new(f).launch(self.win,None,done)

def convert(win,paths,operation):
    titles={'jpeg':'Converter para JPEG','png':'Converter para PNG','resize':'Reduzir para até 1920 px (JPEG)','rotate':'Girar 90° para a direita (PNG)'}
    title=titles[operation]
    d=Adw.AlertDialog(heading=title,body=f'{len(paths)} imagem(ns). Novas cópias na mesma pasta; originais intactos. Metadados EXIF/GPS e perfis de cor não serão preservados. JPEG usa fundo branco para transparências.')
    d.add_response('cancel','Cancelar');d.add_response('go','Criar cópias')
    d.set_default_response('cancel');d.set_close_response('cancel')
    d.set_response_appearance('go',Adw.ResponseAppearance.SUGGESTED)
    def response(_,value):
        if value!='go':return
        ui=Window(win,title)
        status=label('Criando cópias…');ui.body.append(status)
        ui.body.append(label('Você pode fechar esta janela. A operação continuará com limite de tempo.'))
        def done(data,error):
            clear(ui.body)
            if error:ui.body.append(label(error));return
            ui.body.append(label(f"{len(data['paths'])} cópia(s) criada(s).",True))
            for p in data['paths']:ui.body.append(label(Path(p).name))
            if data['failed']:
                ui.body.append(label('Falhas',True))
                for e in data['failed']:ui.body.append(label(e))
        ui.request(dict(action='convert',operation=operation,paths=paths),done,timeout=70)
    d.connect('response',response);d.present(win)
