import os

# Исходный SVG контент
base_svg = f'''
<svg xmlns="http://www.w3.org/2000/svg" width="34" height="34" viewBox="0 0 34 34">
  <rect width="34" height="34" x="0" y="0" rx="2" ry="2" fill="black" fill-opacity="0.5" />
  <path d="M 17,25 L 10,12 L 17,15 L 24,10 L 17,26 Z" fill="white" stroke="none" stroke-width="1" 
        transform="rotate($$$, 17, 17)"/>
</svg>
'''
# <circle cx="16" cy="16" r="16" fill="black" fill-opacity="0.50" />

# Папка для сохранения SVG файлов
# Папка для сохранения SVG файлов
output_folder = os.environ.get("APP_WIND_DIRS_DIR", "wind_dirs")
os.makedirs(output_folder, exist_ok=True)

# with open('wind_dirs/0.svg', "w") as svg_file:
#     svg_file.write(base_svg)

# Генерация SVG файлов
for angle in range(0, 360):
    # Добавляем трансформацию вращения
    rotated_svg = base_svg.replace("$$$", f"{angle}")

    # Имя файла
    file_name = os.path.join(output_folder, f"{angle}.svg")

    # Сохранение SVG файла
    with open(file_name, "w") as svg_file:
        svg_file.write(rotated_svg)

print(f"Сгенерировано 360 SVG файлов в папке '{output_folder}'.")
