ARG IMAGE
FROM $IMAGE
RUN apt-get update -qq \
	&& apt-get install -y -qq --no-install-recommends dbus python3 systemd systemd-sysv >/dev/null \
	&& rm -rf /var/lib/apt/lists/*
CMD ["/sbin/init"]
