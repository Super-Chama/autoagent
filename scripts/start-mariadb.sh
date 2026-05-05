#!/bin/bash
mkdir -p /var/run/mysqld
chown -R mysql:mysql /var/run/mysqld
service mariadb start
echo "MariaDB started"
exec "$@"
