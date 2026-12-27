from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.validators import MinValueValidator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache

from utils.undo import delete_with_undo

from .models import BodyMeasurement

METRICS = (
    'weight', 'chest', 'waist', 'hips', 'left_biceps', 'right_biceps',
    'left_thigh', 'right_thigh', 'left_calf', 'right_calf',
)


class MeasurementForm(forms.ModelForm):
    class Meta:
        model = BodyMeasurement
        fields = ('day', *METRICS)
        localized_fields = METRICS
        widgets = {
            'day': forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date', 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['day'].widget.attrs['max'] = timezone.localdate().isoformat()
        for name in METRICS:
            field = self.fields[name]
            field.validators.append(MinValueValidator(Decimal('0.01')))
            field.widget.attrs.update({'class': 'form-control', 'inputmode': 'decimal'})

    def clean_day(self):
        day = self.cleaned_data['day']
        if day > timezone.localdate():
            raise forms.ValidationError('Wybierz dzisiejszą lub wcześniejszą datę.')
        if BodyMeasurement.objects.filter(user=self.instance.user, day=day).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Masz już wpis z tego dnia. Wybierz „Edytuj” w historii.')
        return day

    def clean(self):
        data = super().clean()
        if not self.errors and all(data.get(name) is None for name in METRICS):
            raise forms.ValidationError('Podaj wagę lub przynajmniej jeden obwód.')
        return data


def measurement_summary(entries, selected):
    metrics = {}
    points = []
    for name in METRICS:
        values = [(row.day, getattr(row, name)) for row in entries if getattr(row, name) is not None]
        metrics[name] = {
            'name': name, 'label': BodyMeasurement._meta.get_field(name).verbose_name,
            'unit': 'kg' if name == 'weight' else 'cm',
            'latest': values[-1][1] if values else None,
            'day': values[-1][0] if values else None,
            'start': values[0][0] if values else None,
            'change': values[-1][1] - values[0][1] if len(values) > 1 else None,
        }
        if name == selected:
            points = [{'day': day.isoformat(), 'value': float(value)} for day, value in values]
    return metrics, points


@method_decorator(never_cache, name='dispatch')
class MeasurementsView(LoginRequiredMixin, View):
    def get(self, request, pk=None):
        return self.page(request, pk)

    def post(self, request, pk=None):
        return self.page(request, pk)

    def page(self, request, pk):
        rows = BodyMeasurement.objects.filter(user=request.user)
        entry = get_object_or_404(rows, pk=pk) if pk else BodyMeasurement(user=request.user, day=timezone.localdate())
        if request.method == 'POST' and pk and 'delete' in request.POST:
            delete_with_undo(request, entry, 'Usunięto pomiar.')
            return redirect('sport:measurements')
        form = MeasurementForm(request.POST if request.method == 'POST' else None, instance=entry)
        if form.is_valid():
            form.save()
            messages.success(request, 'Zapisano pomiar.')
            return redirect('sport:measurements')

        entries = list(rows.order_by('day'))
        selected = request.GET.get('metric')
        if selected not in METRICS:
            selected = 'weight'
        metrics, points = measurement_summary(entries, selected)
        history = [
            (row, [(metrics[name], getattr(row, name)) for name in METRICS if getattr(row, name) is not None])
            for row in reversed(entries)
        ]
        return render(request, 'sport/measurements.html', {
            'form': form, 'editing': pk, 'history': history, 'metrics': metrics,
            'selected': metrics[selected], 'points': points,
        })
