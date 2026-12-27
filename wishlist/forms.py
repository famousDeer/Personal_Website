from urllib.parse import urlsplit

from django import forms

from .models import Wish


class WishForm(forms.ModelForm):
    url = forms.URLField(
        label='Link', required=False, max_length=1000, assume_scheme='https',
        widget=forms.TextInput(attrs={'class': 'form-control', 'inputmode': 'url', 'placeholder': 'https://…'}),
    )

    class Meta:
        model = Wish
        fields = ['title', 'notes', 'url', 'price', 'favorite']
        localized_fields = ['price']
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Np. warsztaty ceramiki'}),
            'notes': forms.Textarea(attrs={
                'class': 'form-control', 'rows': 3, 'placeholder': 'Rozmiar, kolor, termin lub inne wskazówki',
            }),
            'price': forms.TextInput(attrs={'class': 'form-control', 'inputmode': 'decimal', 'placeholder': '0,00'}),
            'favorite': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_url(self):
        url = self.cleaned_data['url']
        if url and urlsplit(url).scheme not in ('http', 'https'):
            raise forms.ValidationError('Podaj link zaczynający się od http:// lub https://.')
        return url
