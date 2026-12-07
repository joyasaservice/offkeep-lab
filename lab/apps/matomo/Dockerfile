# Matomo's fpm-alpine image without its built-in copy of Matomo's code (about 112 MB). The recipe
# keeps the code in lab/state/apps/matomo/html instead, where php-fpm and Caddy both
# read it, so the image's copy would be a second one on disk. The image is flattened, because
# deleting files in a later layer does not shrink an image. Runtime settings are the base's.
FROM matomo:5.14.3-fpm-alpine@sha256:9dd9e01efee9e6b3790142706404463f3dea32cbca3d3c62ea551ceaa7eab020 AS base
RUN rm -rf /usr/src/matomo

FROM scratch
COPY --from=base / /
ENV PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    PHP_INI_DIR=/usr/local/etc/php \
    PHP_MEMORY_LIMIT=256M \
    MATOMO_VERSION=5.14.3
WORKDIR /var/www/html
EXPOSE 9000
STOPSIGNAL SIGQUIT
ENTRYPOINT ["/entrypoint.sh"]
CMD ["php-fpm"]
