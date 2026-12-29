# Lucent — Nautilus Preview

A native, experimental file preview extension for GNOME Files (Nautilus), inspired by the convenience of macOS Quick Look.

**Version 1.9.0**

[Português](#português) · [Documentação em português](LEIAME.md) · [Security](SECURITY.md) · [Disclaimer](DISCLAIMER.md) · [Changelog](CHANGELOG.md)

## English

Lucent adds a resizable side preview panel to Nautilus. Use **Alt+P** or the toolbar button to toggle it. Preview images (including HEIC where supported), video, audio, PDF, text, source code, ZIP listings and folder information. Source highlighting uses Pygments when available, with a basic fallback.

### Requirements

- Target environment: Ubuntu 26.04, Nautilus 50; other distributions are not verified.
- System Python 3, PyGObject, python3-nautilus (Nautilus introspection API 4.1), Pillow, GTK 4.12+ and libadwaita 1.5+.
- Optional: Pygments, FFmpeg/FFprobe, HEIF tools/libheif and Poppler tools; media playback also depends on installed codecs.

### Install, update or remove

From the extracted project directory, as your regular user (no sudo):

```sh
/usr/bin/python3 instalar.py verificar
/usr/bin/python3 instalar.py instalar
```

For an existing installation, use `atualizar` instead of `instalar`. To uninstall, use `remover`. The installer checks known file hashes before replacing or removing files and retains preferences. Finish all file transfers before running `nautilus -q`, then reopen Files. Keep a backup of important files and preferences.

### Testing

```sh
/usr/bin/python3 -B -m unittest discover -s tests -v
```

Tests require the appropriate GTK/GNOME environment and media tools.

### Privacy and safety

The preview implementation is designed for local processing, without telemetry or a preview history. It reads selected files and may reuse GNOME thumbnails. Preferences and legacy organization data remain local. Mounted network filesystems may still cause network reads. Separate decoder processes are **not a security sandbox**. See [SECURITY.md](SECURITY.md).

## Português

Lucent é uma extensão experimental de prévia lateral nativa para o Nautilus. Use **Alt+P** ou o botão da barra superior. Suporta imagens, HEIC conforme os codecs disponíveis, vídeos, áudio, PDF, texto, código-fonte, listagem ZIP e informações de pastas. O painel é redimensionável.

### Requisitos

Ubuntu 26.04 e Nautilus 50 são o ambiente alvo. Outras distribuições ainda não foram validadas. São necessários Python 3 do sistema, PyGObject, python3-nautilus (API 4.1), Pillow, GTK 4.12+ e libadwaita 1.5+. Pygments, FFmpeg, ferramentas HEIF e Poppler são opcionais; a reprodução depende dos codecs instalados.

### Instalação

Na pasta extraída, sem sudo:

```sh
/usr/bin/python3 instalar.py verificar
/usr/bin/python3 instalar.py instalar
```

Para atualizar uma instalação anterior, use `atualizar`; para remover, use `remover`. Conclua transferências antes de executar `nautilus -q` e reabra Arquivos. Preferências são preservadas pelo instalador; mantenha backups. Para testar, execute `/usr/bin/python3 -B -m unittest discover -s tests -v`.

O processamento foi projetado para ser local, sem telemetria ou histórico de prévias. Processos separados de decodificação não constituem uma sandbox. Consulte os avisos de segurança e responsabilidade.

## Credits / Créditos

Maintained by CodingInsaneCat, with AI-assisted development. Integration inspiration: [My Computer for Nautilus](https://github.com/yannmasoch/nautilus-my-computer). Independent project; not affiliated with Apple, GNOME or Canonical. Third-party names identify their respective products.

## License / Licenciamento

Lucent's original code is licensed under the GNU General
Public License v3.0 only (GPL-3.0-only).

See [LICENSE](LICENSE) for the full license terms.

Third-party dependencies remain subject to their
respective licenses.

O código original do Lucent é licenciado sob a GNU
General Public License v3.0 (GPL-3.0-only).

Consulte o arquivo [LICENSE](LICENSE) para conhecer
os termos completos da licença.

As dependências de terceiros permanecem sujeitas
às suas respectivas licenças.
