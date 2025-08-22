#!/bin/bash

source /home/user/code/whisper/env/bin/activate

# Проверяем наличие необходимых программ
if ! command -v ffmpeg &> /dev/null; then
    echo "Ошибка: ffmpeg не установлен. Установите ffmpeg перед запуском скрипта."
    exit 1
fi

if ! command -v whisper &> /dev/null; then
    echo "Ошибка: whisper не установлен. Установите whisper (OpenAI Whisper) перед запуском скрипта."
    exit 1
fi

# Обрабатываем каждый MP4 файл в текущей директории
for mp4file in *.mp4; do
    if [ -f "$mp4file" ]; then
        echo "Обрабатываем файл: $mp4file"
        
        # Извлекаем аудиодорожку
        audiofile="${mp4file%.*}.aac"
        echo "Извлекаем аудио в $audiofile..."
        ffmpeg -i "$mp4file" -vn -acodec copy "$audiofile" -y
        
        # Генерируем субтитры с помощью Whisper
        srtfile="${mp4file%.*}.srt"
        echo "Генерируем субтитры в $srtfile..."
        whisper --model small "$audiofile" --task transcribe --output_format srt --output_dir "./" --fp16 False
        
        # Проверяем, создались ли субтитры
        if [ ! -f "$srtfile" ]; then
            echo "Ошибка: не удалось создать файл субтитров $srtfile"
            rm "$audiofile"
            continue
        fi
	
        # Встраиваем субтитры в исходный MP4 файл
        tempfile="temp_${mp4file}"
        echo "Встраиваем субтитры в $mp4file..."
        ffmpeg -i "$mp4file" -i "$srtfile" -c copy -c:s mov_text -metadata:s:s:0 language=original "$tempfile" -y
        
        # Проверяем успешность операции и заменяем исходный файл
        if [ $? -eq 0 ]; then
            mv "$tempfile" "$mp4file"
            echo "Готово! $mp4file теперь с субтитрами."
            
            # Удаляем временные файлы
            rm "$audiofile"
        else
            echo "Ошибка при встраивании субтитров в $mp4file"
            rm "$tempfile" "$audiofile" 
        fi
        
        echo "--------------------------------------------------"
    fi
done

echo "Все файлы обработаны."
