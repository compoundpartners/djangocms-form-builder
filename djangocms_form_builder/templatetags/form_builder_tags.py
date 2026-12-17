from django import template
from django.apps import apps
from django.forms.widgets import ChoiceWidget
from django.template.loader import render_to_string
from django.utils.html import mark_safe

from .. import constants, recaptcha
from ..helpers import get_option
from ..settings import FORM_TEMPLATE

register = template.Library()
attr_dict = constants.attr_dict
default_attr = constants.default_attr


if apps.is_installed("crispy_forms"):
    from crispy_forms.helper import FormHelper
    from crispy_forms.utils import render_crispy_form as render_form_implementation

    crispy_forms_installed = True
else:
    crispy_forms_installed = False

    def render_form_implementation(form, helper=None, context=None):
        return str(form)

    class FormHelper:
        def __init__(self, form):
            self.form = form


@register.filter
def add_placeholder(form):
    """Adds placeholder based on a form field's title"""
    for field_name, _ in form.fields.items():
        form.fields[field_name].widget.attrs["placeholder"] = form.fields[
            field_name
        ].label
    return form


@register.simple_tag()
def render_form(form, **kwargs):
    """Renders form either with crispy_forms if installed and form has helper or with
    django-formset's means"""
    if crispy_forms_installed:
        helper = kwargs.pop("helper", None) or getattr(form, "helper", None)
        if helper is None and get_option(form, "crispy_form"):
            helper = FormHelper(form=form)
        if helper is not None:
            helper.form_tag = False
            helper.disable_csrf = True
            return mark_safe(render_form_implementation(form, helper, None))
    template = kwargs.pop("template", FORM_TEMPLATE)
    return render_to_string(template, {"form": form, **kwargs})


def get_bound_field(form, formfield):
    if form:
        # Iterate all bound fields (visible *and* hidden) so hidden widgets
        # are found - visible_fields() alone would skip them.
        for field in form:
            if field.name == formfield:
                return field
    return None


def attrs_for_widget(widget, item, additional_classes=None):
    if widget.__class__.__name__ in constants.attr_dict:
        cls = attr_dict[widget.__class__.__name__].get(item, default_attr[item])
    else:
        cls = default_attr[item]
    if cls:
        if additional_classes:
            cls += " " + additional_classes
    else:
        cls = additional_classes or ""
    return {"class": cls}


#: Renders a list of choices as individually wrapped radio buttons or
#: checkboxes, so that the frontend's classes land at the right nesting level.
CHOICE_GROUP_TEMPLATE = "djangocms_form_builder/widgets/mutliple_input.html"


def is_choice_group(widget):
    """Is this widget a set of radio buttons or checkboxes built from choices?

    Django marks exactly those widgets with ``use_fieldset``. ``Select`` and
    its multiple variant are choice widgets too, but render a single control,
    so they are excluded.
    """
    return isinstance(widget, ChoiceWidget) and widget.use_fieldset


def render_choice_group(field, widget_attr, group_attr, option_label_attr):
    """Render a choice group's options via ``CHOICE_GROUP_TEMPLATE``.

    Rendered here rather than through ``BoundField.as_widget`` so that the
    frontend's CSS classes can be handed to the template as context. Passing
    them in ``attrs`` - as this tag used to - makes Django emit them as
    ``label_class`` and ``div_class`` attributes on every ``<input>``, which
    are not valid HTML.
    """
    widget = field.field.widget
    attrs = field.build_widget_attrs(widget_attr, widget)
    if field.auto_id and "id" not in widget.attrs:
        attrs.setdefault("id", field.auto_id)
    context = widget.get_context(field.html_name, field.value(), attrs)
    context["group_class"] = group_attr.get("class", "")
    context["option_label_class"] = option_label_attr.get("class", "")
    # Use the form's renderer so the widget templates resolve exactly as they
    # do for any other widget.
    return field.form.renderer.render(CHOICE_GROUP_TEMPLATE, context)


@register.simple_tag(takes_context=False)
def render_widget(form, form_field, **kwargs):
    field = get_bound_field(form, form_field)
    if field is None:
        return ""
    if field.is_hidden:
        # Hidden fields render bare - no label, wrapper div or help text.
        return mark_safe(str(field))
    widget = field.field.widget
    group_field = is_choice_group(widget)
    floating_labels = get_option(form, "floating_labels")
    if widget.attrs.pop("no_field_sep", False):
        field_sep = ""
    else:
        field_sep = get_option(form, "field_sep", constants.DEFAULT_FIELD_SEP)
    widget_attr = kwargs
    if form.is_bound:
        add_classes = "is_invalid" if field.errors else "is_valid"
    else:
        add_classes = None
    widget_attr.update(
        attrs_for_widget(widget, "input", additional_classes=add_classes)
    )
    label_attr = attrs_for_widget(widget, "label")
    grp_attrs = attrs_for_widget(widget, "group")
    describedby = {}
    if field.help_text:
        # A choice group has no id_for_label, which would leave every one of
        # them pointing at a bare "hints_".
        hint_id = f"hints_{field.id_for_label or field.html_name}"
        help_text = f'<div id="{hint_id}" class="form-text">{field.help_text}</div>'
        describedby = {"aria-describedby": hint_id}
        if not group_field:
            widget_attr.update(describedby)
    else:
        help_text = ""
    input_type = getattr(widget, "input_type", None)
    if floating_labels:
        if input_type not in ("checkbox", "radio"):
            # Checkboxes and radio buttons never float their label, and
            # "placeholder" is not a valid attribute on either of them.
            widget_attr.setdefault("placeholder", "-")
            field_sep += " form-floating"  # TODO: Only true for Bootstrap5
    div_attrs = attrs_for_widget(widget, "div", field_sep)
    if field.field.required:
        div_attrs["class"] = div_attrs.get("class", "") + " required"
    if group_field:
        # The help text describes the group, so it hangs off the fieldset
        # rather than off each individual input.
        div_attrs.update(describedby)
    div_attrs = " ".join([f'{key}="{value}"' for key, value in div_attrs.items()])
    errors = "".join(
        f'<div class="invalid-feedback">{error}</div>' for error in field.errors
    )
    if group_field:
        # WCAG 1.3.1 (technique H71): controls sharing a name are only a group
        # if they are marked up as one. A <label> cannot name a group - Django
        # deliberately renders it without a "for" attribute here - so the
        # options go in a fieldset named by a legend.
        options = render_choice_group(field, widget_attr, grp_attrs, label_attr)
        legend_attr = attrs_for_widget(widget, "legend")
        legend = field.legend_tag(attrs=legend_attr) if field.label else ""
        return mark_safe(
            f"<fieldset {div_attrs}>{legend}{options}{errors}{help_text}</fieldset>"
        )
    input_first = (
        floating_labels
        or input_type == "checkbox"
        or input_type == "select"
        and floating_labels
    )
    rendered = field.as_widget(attrs=widget_attr)
    label = field.label_tag(attrs=label_attr) if field.label else ""
    if input_first:
        render = f"<div {div_attrs}>{rendered}{label}{errors}{help_text}</div>"
    else:
        render = f"<div {div_attrs}>{label}{rendered}{errors}{help_text}</div>"
    return mark_safe(render)


@register.simple_tag(takes_context=False)
def render_recaptcha_widget(form):
    if recaptcha.installed:
        return render_widget(form, recaptcha.field_name)
    return ""


@register.filter_function
def get_fieldset(form):
    """returns the fieldsets of a form if available or generates a fieldset as a
    list of all fields"""
    if hasattr(form, "get_fieldsets") and callable(form.get_fieldsets):
        return form.get_fieldsets()
    elif hasattr(form, "Meta") and hasattr(form.Meta, "fieldsets"):
        return form.Meta.fieldsets
    return ((None, {"fields": [field.name for field in form.visible_fields()]}),)
