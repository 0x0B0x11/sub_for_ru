#!/bin/bash

# Проверяем наличие ffmpeg
if ! command -v ffmpeg &> /dev/null; then
    echo "Ошибка: ffmpeg не установлен. Установите ffmpeg перед запуском скрипта."
    exit 1
fi

# Обрабатываем каждый MP4 файл в текущей директории
for mp4file in *.mp4; do
    if [ -f "$mp4file" ]; then
        echo "Обрабатываем файл: $mp4file"
        
        # Формируем имена файлов субтитров
        basename="${mp4file%.*}"
        srtfile_eng="${basename}.srt"
        srtfile_rus="${basename}_ru.srt"
        
        # Проверяем наличие субтитров
        subtitles_args=""
        subtitle_count=0
        
        if [ -f "$srtfile_eng" ]; then
            subtitles_args="$subtitles_args -i \"$srtfile_eng\""
            subtitle_count=$((subtitle_count + 1))
            echo "Найдены английские субтитры: $srtfile_eng"
        else
            echo "Предупреждение: английские субтитры $srtfile_eng не найдены"
        fi
        
        if [ -f "$srtfile_rus" ]; then
            subtitles_args="$subtitles_args -i \"$srtfile_rus\""
            subtitle_count=$((subtitle_count + 1))
            echo "Найдены русские субтитры: $srtfile_rus"
        else
            echo "Предупреждение: русские субтитры $srtfile_rus не найдены"
        fi
        
        # Пропускаем, если субтитры вообще не найдены
        if [ $subtitle_count -eq 0 ]; then
            echo "Ошибка: субтитры для $mp4file не найдены, пропускаем..."
            continue
        fi
        
        # Формируем параметры для ffmpeg в зависимости от количества субтитров
        metadata_args=""
        if [ $subtitle_count -eq 2 ]; then
            metadata_args="-c copy -c:s mov_text -metadata:s:s:0 language=eng -metadata:s:s:1 language=rus"
        else
            metadata_args="-c copy -c:s mov_text -metadata:s:s:0 language=$( [ -f "$srtfile_eng" ] && echo "eng" || echo "rus" )"
        fi
        
        # Встраиваем субтитры в MP4 файл
        tempfile="temp_${mp4file}"
        echo "Встраиваем субтитры в $mp4file..."
        eval ffmpeg -i "\"$mp4file\"" $subtitles_args $metadata_args "\"$tempfile\"" -y
        
        # Проверяем успешность операции и заменяем исходный файл
        if [ $? -eq 0 ]; then
            mv "$tempfile" "$mp4file"
            echo "Готово! $mp4file теперь с субтитрами."
            
            # Удаляем файлы субтитров, если они существуют
            [ -f "$srtfile_eng" ] && rm "$srtfile_eng"
            [ -f "$srtfile_rus" ] && rm "$srtfile_rus"
        else
            echo "Ошибка при встраивании субтитров в $mp4file"
            rm "$tempfile"
        fi
        
        echo "--------------------------------------------------"
    fi
done

echo "Все файлы обработаны."