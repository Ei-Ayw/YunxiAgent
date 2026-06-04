FROM elasticsearch:8.17.0

# 安装 IK 中文分词插件 (换成 infinilabs 提供的镜像地址，通常在国内下载更稳定)
RUN ./bin/elasticsearch-plugin install --batch https://get.infini.cloud/elasticsearch/analysis-ik/8.17.0
