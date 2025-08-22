#!/bin/bash

# Проверяем наличие ffmpeg и ffprobe
if ! command -v ffmpeg &> /dev/null; then
    echo "Ошибка: ffmpeg не установлен. Установите ffmpeg перед запуском скрипта."
    exit 1
fi

if ! command -v ffprobe &> /dev/null; then
    echo "Ошибка: ffprobe не установлен. Установите ffprobe перед запуском скрипта."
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
        subtitle_count=0
        eng_found=0
        rus_found=0
        
        if [ -f "$srtfile_eng" ]; then
            subtitle_count=$((subtitle_count + 1))
            eng_found=1
            echo "Найдены английские субтитры: $srtfile_eng"
        else
            echo "Предупреждение: английские субтитры $srtfile_eng не найдены"
        fi
        
        if [ -f "$srtfile_rus" ]; then
            subtitle_count=$((subtitle_count + 1))
            rus_found=1
            echo "Найдены русские субтитры: $srtfile_rus"
        else
            echo "Предупреждение: русские субтитры $srtfile_rus не найдены"
        fi
        
        # Пропускаем, если субтитры вообще не найдены
        if [ $subtitle_count -eq 0 ]; then
            echo "Ошибка: субтитры для $mp4file не найдены, пропускаем..."
            continue
        fi
        
        # Проверяем формат SRT-файлов
        if [ $eng_found -eq 1 ]; then
            if ! grep -qE '^[0-9]+$' "$srtfile_eng" || ! grep -qE '^[0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3} --> [0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3}$' "$srtfile_eng"; then
                echo "Ошибка: файл $srtfile_eng имеет некорректный формат SRT, пропускаем..."
                continue
            fi
        fi
        if [ $rus_found -eq 1 ]; then
            if ! grep -qE '^[0-9]+$' "$srtfile_rus" || ! grep -qE '^[0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3} --> [0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3}$' "$srtfile_rus"; then
                echo "Ошибка: файл $srtfile_rus имеет некорректный формат SRT, пропускаем..."
                continue
            fi
        fi
        
        # Формируем массив аргументов для ffmpeg
        ffmpeg_args=( -i "$mp4file" -y )
        
        # Добавляем субтитры
        sub_index=1  # Индекс для -map, начиная с 1 для первого -i субтитров
        metadata_args=()
        subtitle_maps=()
        
        if [ $eng_found -eq 1 ]; then
            ffmpeg_args+=( -i "$srtfile_eng" )
            subtitle_maps+=( -map $sub_index )
            metadata_args+=( -metadata:s:s:$((sub_index - 1)) language=eng )
            sub_index=$((sub_index + 1))
        fi
        
        if [ $rus_found -eq 1 ]; then
            ffmpeg_args+=( -i "$srtfile_rus" )
            subtitle_maps+=( -map $sub_index )
            metadata_args+=( -metadata:s:s:$((sub_index - 1)) language=rus )
            sub_index=$((sub_index + 1))
        fi
        
        # Добавляем общие параметры
        ffmpeg_args+=( -c:v copy -c:a copy -c:s mov_text -map 0:v -map 0:a "${subtitle_maps[@]}" "${metadata_args[@]}" )
        
        # Временный файл
        tempfile="temp_${basename}.mp4"
        
        # Выводим команду для диагностики
        echo "Команда ffmpeg: ffmpeg ${ffmpeg_args[*]} \"$tempfile\""
        
        # Выполняем ffmpeg
        ffmpeg "${ffmpeg_args[@]}" "$tempfile" 2> ffmpeg_error.log
        
        # Проверяем успешность операции
        if [ $? -eq 0 ]; then
            # Проверяем, что субтитры действительно добавлены
            subtitle_info=$(ffprobe -v error -show_streams -select_streams s "$tempfile" | grep language)
            echo "Проверка субтитров в $tempfile:"
            echo "$subtitle_info"
            
            # Проверяем, что ожидаемые субтитры добавлены
            subtitles_ok=1
            if [ $eng_found -eq 1 ] && ! echo "$subtitle_info" | grep -q "language=eng"; then
                echo "Ошибка: английские субтитры не были добавлены в $mp4file"
                subtitles_ok=0
            fi
            if [ $rus_found -eq 1 ] && ! echo "$subtitle_info" | grep -q "language=rus"; then
                echo "Ошибка: русские субтитры не были добавлены в $mp4file"
                subtitles_ok=0
            fi
            
            if [ $subtitles_ok -eq 1 ]; then
                # Заменяем исходный файл
                mv "$tempfile" "$mp4file"
                echo "Готово! $mp4file теперь с субтитрами."
                
                # Удаляем файлы субтитров, если они существуют
                [ $eng_found -eq 1 ] && rm "$srtfile_eng" && echo "Удален файл: $srtfile_eng"
                [ $rus_found -eq 1 ] && rm "$srtfile_rus" && echo "Удален файл: $srtfile_rus"
            else
                echo "Ошибка: не все субтитры были добавлены в $mp4file, субтитры не удаляются"
                rm "$tempfile" 2>/dev/null
                cat ffmpeg_error.log
            fi
        else
            echo "Ошибка при встраивании субтитров в $mp4file, субтитры не удаляются"
            rm "$tempfile" 2>/dev/null
            cat ffmpeg_error.log
        fi
        
        echo "--------------------------------------------------"
    fi
done

echo "Все файлы обработаны."