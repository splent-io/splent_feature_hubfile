from locust import HttpUser, TaskSet, task
from splent_framework.environment.host import get_host_for_locust_testing


class HubfileBehavior(TaskSet):
    @task(3)
    def workbench_content(self):
        self.client.get(
            "/hubfiles/1/workbench-content", name="/hubfiles/[id]/workbench-content"
        )

    @task(2)
    def raw(self):
        self.client.get("/hubfiles/raw/1/file1.uvl", name="/hubfiles/raw/[id]/[name]")

    @task
    def file_page(self):
        self.client.get(
            "/doi/10.1234/dataset1/files/file1.uvl", name="/doi/[doi]/files/[name]"
        )


class HubfileUser(HttpUser):
    tasks = [HubfileBehavior]
    min_wait = 5000
    max_wait = 9000
    host = get_host_for_locust_testing()
