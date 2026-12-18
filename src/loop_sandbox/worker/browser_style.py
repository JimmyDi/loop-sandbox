"""Color and sizing rules scoped to the desktop browser controls."""


def apply_style(provider, dark):
    header, strip, field, border, text, muted, accent, hover = (
        ("#20232c", "#171a21", "#303541", "#414958", "#f3f5fc", "#b1bacb", "#acbaff", "#393f4d")
        if dark
        else (
            "#fafbfe",
            "#e9edf4",
            "#ffffff",
            "#d6dce7",
            "#222b3c",
            "#556276",
            "#4856cd",
            "#e2e7f2",
        )
    )
    css = f"""
    #loop-header, #loop-tabs > header {{
        background: {header}; color: {text}; border: none; box-shadow: none;
        font: 13px 'DejaVu Sans'; text-shadow: none;
    }}
    #loop-header {{ padding: 7px 12px; min-height: 38px; }}
    #loop-brand {{ color: {text}; font-weight: bold; font-size: 16px; margin: 0 12px 0 4px; }}
    #loop-header button, #loop-tabs > header button {{
        color: {text}; background: transparent; padding: 0; margin: 0;
        border: none; box-shadow: none; border-radius: 8px; min-width: 32px;
        min-height: 32px; -gtk-icon-shadow: none;
    }}
    #loop-header button:disabled {{ color: alpha({muted}, .44); }}
    #loop-header button:hover, #loop-tabs > header button:hover {{ background: {hover}; }}
    #loop-header button.titlebutton {{
        background: alpha({muted}, .10); color: {muted}; margin: 5px 1px;
        min-width: 28px; min-height: 28px; border-radius: 50%;
    }}
    #loop-header button.minimize image {{ -gtk-icon-transform: translateY(-3px) scale(1.15); }}
    #loop-header button.maximize image {{ -gtk-icon-transform: scale(1.35); }}
    #loop-header button.titlebutton:hover {{ background: alpha({muted}, .21); color: {text}; }}
    #loop-header button.titlebutton:active {{ background: alpha({muted}, .32); }}
    #loop-header button.titlebutton.close:hover {{ color: white; background: #dc4052; }}
    #loop-header button.titlebutton.close:active {{ background: #ba293a; }}
    #loop-header separator {{ background: {border}; margin: 7px 6px; }}
    #loop-address {{ background: {field}; color: {text}; border: 1px solid {border};
        border-radius: 18px; padding: 0 14px; min-height: 34px; margin: 0 12px;
        box-shadow: none; font: 13px 'DejaVu Sans'; caret-color: {text}; }}
    #loop-address:focus {{ border-color: {accent}; box-shadow: 0 0 0 2px alpha({accent},.15); }}
    #loop-address image {{ color: {muted}; margin-right: 9px; }}
    #loop-address progress {{ background: {accent}; border: none; min-height: 3px; }}
    #loop-tabs > header {{ background: {strip}; padding: 5px 10px; }}
    #loop-tabs > header tab {{ color: {muted}; padding: 0 6px 0 12px; margin: 0 2px;
        border: none; border-radius: 8px; box-shadow: none; min-height: 31px; }}
    #loop-tabs > header tab:hover {{ background: {hover}; }}
    #loop-tabs > header tab:checked {{ background: {field}; color: {text};
        box-shadow: 0 1px 3px alpha(black, .12); }}
    #loop-tabs > header tab button {{ min-width: 22px; min-height: 22px; color: {muted}; }}
    #loop-tabs > header tab button image {{ -gtk-icon-transform: scale(.75); }}
    """
    provider.load_from_data(css.encode())
