# Bagisto + Nginx + PHP-FPM dalam SATU kontainer (bagisto_core),
# sehingga batas cgroup (docker update) berlaku untuk keduanya.
FROM php:8.3-fpm

# 1. System dependencies (Bagisto) + Nginx + Supervisor
RUN apt-get update && apt-get install -y --no-install-recommends \
    nginx supervisor git curl zip unzip \
    libpng-dev libonig-dev libxml2-dev libzip-dev libicu-dev \
    libjpeg-dev libfreetype6-dev libwebp-dev \
    && rm -rf /var/lib/apt/lists/*

# 2. PHP extensions (opcache DITAMBAHKAN; sebelumnya tidak aktif)
RUN docker-php-ext-configure gd --with-freetype --with-jpeg --with-webp \
    && docker-php-ext-install -j"$(nproc)" \
       pdo_mysql mbstring exif pcntl bcmath gd zip intl calendar opcache

# 3. Composer (versi mayor dipin)
COPY --from=composer:2 /usr/bin/composer /usr/bin/composer

# 4. Konfigurasi runtime
COPY docker/php.ini             /usr/local/etc/php/conf.d/zz-testbed.ini
COPY docker/php-fpm-pool.conf   /usr/local/etc/php-fpm.d/zz-tuning.conf
COPY docker/nginx.conf          /etc/nginx/nginx.conf
COPY docker/supervisord.conf    /etc/supervisor/testbed-supervisord.conf

ENV PM_MAX_CHILDREN=12

WORKDIR /var/www/html

# 5. Source Bagisto berada di HOST dan di-mount ke /var/www/html (lihat docker-compose.yml).
#    Image hanya berisi runtime (Nginx, PHP-FPM, ekstensi, Composer).
#    Jalankan artisan/composer HANYA lewat: docker exec bagisto_core ...

EXPOSE 80
CMD ["/usr/bin/supervisord", "-n", "-c", "/etc/supervisor/testbed-supervisord.conf"]
