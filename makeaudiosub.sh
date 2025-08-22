#!/bin/bash

# Проверяем наличие необходимых программ


#if ! command -v ffmpeg &> /dev/null; then
#    echo "Ошибка: ffmpeg не установлен. Установите ffmpeg перед запуском скрипта."
#    exit 1
#fi

#if ! command -v whisper &> /dev/null; then
#    echo "Ошибка: whisper не установлен. Установите whisper (OpenAI Whisper) перед запуском скрипта."
#    exit 1
#fi

# Обрабатываем каждый MP4 файл в текущей директории
for mp4file in *.mp4; do
    if [ -f "$mp4file" ]; then
        echo "Обрабатываем файл: $mp4file"

        # Извлекаем аудиодорожку (в wav для совместимости)
        audiofile="${mp4file%.*}.wav"
        echo "Извлекаем аудио в $audiofile..."
        ffmpeg -i "$mp4file" -vn -ac 1 -ar 16000 -c:a pcm_s16le "$audiofile" -y

        # Генерируем субтитры с помощью Whisper
        srtfile="${mp4file%.*}.srt"
        echo "Генерируем субтитры в $srtfile..."
        source /home/user/code/whisper/env/bin/activate
        whisper --model small "$audiofile" --task transcribe --output_format srt --output_dir "./" --fp16 False
        deactivate
        if [ ! -f "$srtfile" ]; then
            echo "Ошибка: не удалось создать файл субтитров $srtfile"
            rm "$audiofile"
            continue
        fi

        # Разбиваем аудио на сегменты ≤30 сек
        mkdir -p chunks
        echo "Разбиваем аудио на сегменты..."
        ffmpeg -i "$audiofile" -f segment -segment_time 30 -c copy chunks/chunk_%03d.wav -y

        # Переводим сегменты в conda-окружении
        mkdir -p translated
        echo "Переводим аудио сегменты..."
        source /home/user/miniconda3/bin/activate
        conda activate seamless
        
	for chunk in chunks/chunk_*.wav; do
            base=$(basename "$chunk" .wav)
	    out_audio="translated/${base}_ru.wav"
	    out_text="translated/${base}_ru.txt"

           echo "Переводим $chunk → $out_audio"
           
           # Дополнительно сохраняем текст перевода
           m4t_predict "$chunk" \
               --task S2TT \
               --tgt_lang rus \
               --output_path "$out_text" \
               --model_name seamlessM4T_medium
               
           # Перевод + синтез речи
           m4t_predict "$out_text" \
               --task T2ST \
               --tgt_lang rus \
               --output_path "$out_audio" \
               --model_name seamlessM4T_medium


           done


	conda deactivate

        # Склеиваем переведённые куски
        echo "Склеиваем переведённые сегменты..."
        ls translated/*.wav | sort | sed "s/^/file '/;s/\$/'/" > translated_list.txt
        translated_audio="${mp4file%.*}_ru.wav"
        ffmpeg -f concat -safe 0 -i translated_list.txt -c copy "$translated_audio" -y

        # Добавляем субтитры и дополнительную русскую аудиодорожку
        tempfile="temp_${mp4file}"
        echo "Добавляем дорожку и субтитры в $mp4file..."
        ffmpeg -i "$mp4file" -i "$srtfile" -i "$translated_audio" \
            -map 0:v -map 0:a -map 2:a -map 1 \
            -c:v copy -c:a aac -c:s mov_text \
            -metadata:s:a:1 language=rus \
            -metadata:s:s:0 language=original \
            "$tempfile" -y

        if [ $? -eq 0 ]; then
            mv "$tempfile" "$mp4file"
            echo "Готово! $mp4file теперь с субтитрами и русской аудиодорожкой."
            rm "$audiofile" "$srtfile" "$translated_audio"
            rm -rf chunks translated translated_list.txt
        else
            echo "Ошибка при добавлении дорожек в $mp4file"
            rm -f "$tempfile"
        fi

        echo "--------------------------------------------------"
    fi
done

echo "Все файлы обработаны."

