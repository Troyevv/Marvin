"""Metadata-only category mapping for the low-level regression reader."""

CATEGORIES = {
    "Изображения": "jpg jpeg png gif webp tif bmp heic svg raw",
    "Видео": "mp4 mov mkv avi webm m4v",
    "Аудио": "mp3 wav flac ogg aac m4a",
    "Архивы": "zip 7z rar gz tar bz2 iso",
    "Документы": "doc docx odt pdf txt md xls xlsx ods csv ppt pptx",
    "Приложения": "exe msi dll sys appx msix",
}
BY_EXT = {ext: group for group, values in CATEGORIES.items() for ext in values.split()}


def classification(name, directory, modified, providers, observed):
    _, dot, ext = name.rpartition(".")
    suffix = (dot + ext).casefold() if dot and ext else ""
    temp = (
        not directory
        and modified is not None
        and suffix in providers
        and observed - modified / 1e9 >= 7 * 86400
    )
    category = "Временные файлы" if temp else BY_EXT.get(suffix[1:], "Прочее")
    return category, temp
